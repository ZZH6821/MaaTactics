"""Authenticated loopback transport for the desktop and the MCP stdio relay."""

import argparse
import asyncio
import base64
import json
import logging
import os
import secrets
import struct
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator

from maatactics.adapters.runtime import create_service
from maatactics.application import TacticsService
from maatactics.domain import TacticsError, operation_source

DEFAULT_ENDPOINT = Path("runtime/desktop.json")
HOST = "127.0.0.1"
REQUEST_BYTES = 4 * 1024 * 1024
RESPONSE_BYTES = 96 * 1024 * 1024


async def read_message(reader: asyncio.StreamReader, maximum: int) -> dict:
    (size,) = struct.unpack("!I", await reader.readexactly(4))
    if size > maximum:
        raise ValueError("Local message exceeds the size limit")
    message = json.loads(await reader.readexactly(size))
    if not isinstance(message, dict):
        raise ValueError("Local message must be an object")
    return message


async def write_message(writer: asyncio.StreamWriter, message: dict, maximum: int) -> None:
    payload = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > maximum:
        raise ValueError("Local message exceeds the size limit")
    writer.write(struct.pack("!I", len(payload)))
    writer.write(payload)
    await writer.drain()


class LocalClient:
    def __init__(self, endpoint: Path, *, source: str = "mcp"):
        self.endpoint = endpoint
        self.source = source

    async def request(self, method: str, **fields) -> dict:
        try:
            config = json.loads(self.endpoint.read_text(encoding="utf-8"))
            async with asyncio.timeout(45):
                reader, writer = await asyncio.open_connection(HOST, config["port"])
                try:
                    await write_message(
                        writer,
                        {
                            **fields,
                            "method": method,
                            "token": config["token"],
                            "source": self.source,
                        },
                        REQUEST_BYTES,
                    )
                    response = await read_message(reader, RESPONSE_BYTES)
                finally:
                    writer.close()
        except (OSError, EOFError, ValueError, KeyError, TypeError) as error:
            raise TacticsError("SERVICE_UNAVAILABLE", str(error), retryable=True) from error
        if "error" in response:
            error = response["error"]
            raise TacticsError(
                error["code"],
                error["message"],
                retryable=error["retryable"],
                effect_may_have_occurred=error["effect_may_have_occurred"],
                details=error.get("details"),
            )
        return response["data"]

    async def call(self, kind: str, args: dict) -> dict:
        return await self.request("call", kind=kind, arguments=args)

    async def read_resource(self, uri: str) -> tuple[str, str | bytes]:
        result = await self.request("resource", uri=uri)
        return result["mime"], base64.b64decode(result["blob"]) if "blob" in result else result[
            "text"
        ]


async def listen(service: TacticsService, token: str, port: int) -> asyncio.Server:
    from maatactics.adapters.mcp.server import input_schemas

    validators = {name: Draft202012Validator(schema) for name, schema in input_schemas().items()}

    async def dispatch(request: dict) -> dict:
        method = request.get("method")
        if method == "call":
            kind = request.get("kind")
            validator = validators.get(kind) if isinstance(kind, str) else None
            if validator is None:
                raise TacticsError("CAPABILITY_UNSUPPORTED", "Unknown tool")
            args = request.get("arguments", {})
            error = next(validator.iter_errors(args), None)
            if error:
                raise TacticsError("INVALID_ARGUMENT", error.message)
            return await service.call(kind, args)
        if method == "resource" and isinstance(request.get("uri"), str):
            mime, value = service.read_resource(request["uri"])
            if isinstance(value, bytes):
                return {"mime": mime, "blob": base64.b64encode(value).decode("ascii")}
            return {"mime": mime, "text": value}
        if method == "desktop_status":
            session = await service.call("get_session_status", {})
            recent = service.recent_operations(limit=20)["operations"]
            active_id = session.get("active_operation_id")
            if active_id and all(op["operation_id"] != active_id for op in recent):
                active = service.sessions[session["session_id"]].operations[active_id].public()
                recent = [active, *recent[:-1]]
            return {
                "session": session,
                "operations": recent,
                "roster_storage": service.rosters is not None,
                "profiles": {
                    name: "startup" in profile or name == "mock"
                    for name, profile in service.devices.profiles.items()
                },
            }
        raise TacticsError("INVALID_ARGUMENT", "Unknown local request")

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = await asyncio.wait_for(read_message(reader, REQUEST_BYTES), 5)
            supplied = request.get("token")
            if not isinstance(supplied, str) or not secrets.compare_digest(
                supplied.encode("utf-8"), token.encode("ascii")
            ):
                raise TacticsError("LOCAL_AUTH_FAILED", "Invalid local service token")
            context = operation_source.set("gui" if request.get("source") == "gui" else "mcp")
            try:
                await write_message(writer, {"data": await dispatch(request)}, RESPONSE_BYTES)
            finally:
                operation_source.reset(context)
        except (OSError, EOFError):
            pass
        except (TacticsError, ValueError, RecursionError) as error:
            if not isinstance(error, TacticsError):
                error = TacticsError("INVALID_ARGUMENT", str(error))
            try:
                await write_message(writer, {"error": error.to_dict()}, RESPONSE_BYTES)
            except (OSError, EOFError):
                pass
        finally:
            writer.close()

    return await asyncio.start_server(handle, HOST, port, reuse_address=False)


async def serve_local(service: TacticsService, endpoint: Path, port: int) -> None:
    token = secrets.token_hex(32)
    server = await listen(service, token, port)
    payload = json.dumps({"port": server.sockets[0].getsockname()[1], "token": token})
    try:
        async with server:
            endpoint.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=endpoint.parent, delete=False
            ) as handle:
                temporary = Path(handle.name)
                handle.write(payload)
            try:
                os.replace(temporary, endpoint)
            finally:
                temporary.unlink(missing_ok=True)
            print(f"MaaTactics local service ready. Endpoint file: {endpoint}", flush=True)
            await server.serve_forever()
    finally:
        try:
            await service.close()
        finally:
            if endpoint.exists() and endpoint.read_text(encoding="utf-8") == payload:
                endpoint.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="MaaTactics shared local device service")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--mock", action="store_true", help="Use generated fixtures")
    mode.add_argument("--config", type=Path, help="Use explicit local TOML device profiles")
    parser.add_argument("--endpoint", type=Path, default=DEFAULT_ENDPOINT)
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(serve_local(create_service(args.config), args.endpoint.resolve(), args.port))
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
