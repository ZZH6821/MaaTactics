"""MCP adapter. All execution and state management live in TacticsService."""

import argparse
import asyncio
import base64
import json
import logging
import sys
from importlib.resources import files
from pathlib import Path
from typing import Any

import anyio
from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError

from maatactics import __version__
from maatactics.adapters.local import LocalClient
from maatactics.adapters.runtime import create_service
from maatactics.application import TacticsService
from maatactics.domain import TacticsError

DESCRIPTIONS = {
    "connect_device": "Connect a configured device profile; returns an asynchronous operation receipt.",
    "start_game": "Wake a configured device and run MAA StartUp to the Arknights home screen. Opens or reuses the device session and can switch to the locally configured account. Poll the operation for home verification and the current epoch.",
    "get_session_status": "Read cached session status and capabilities; this is not a game-state detector.",
    "disconnect_device": "Stop input and destroy the session worker; does not pause or abandon the game.",
    "get_screenshot": "Capture a fresh screenshot, or explicitly allow a recent cached frame. Returns image content.",
    "get_battle_state": "Read the latest observation and unsupported fields. Intent history is not confirmed deployment.",
    "get_deployable_operators": "Read cached deployment-card observations; unidentified names remain unknown. Capture first.",
    "get_deployed_operators": "Read cached engine position estimates; these are not visually confirmed deployments.",
    "get_operator_roster": "Read the latest locally saved operator roster by account key, without connecting to the device.",
    "set_battle_speed": "Set absolute speed 1 or 2 with before/after recognition. Already-correct speed issues no toggle; unknown UI is refused.",
    "set_stage": "Bind a validated MAA stage coordinate map; does not navigate or start a battle.",
    "deploy_operator": "Submit one deployment using a fresh observation; task completion does not prove game effect.",
    "retreat_operator": "Attempt retreat by coordinate or, with a persistent runtime, operator name; verify screenshots.",
    "use_skill": "Try one skill by coordinate or persistent operator name without unbounded readiness waits.",
    "get_operation": "Read an accepted operation result and evidence IDs without issuing device input.",
    "list_operations": "List recent operation receipts from the GUI and MCP, optionally for one session.",
    "cancel_operation": "Request cooperative cancellation; issued inputs cannot be rolled back.",
    "stop_operations": "Stop new inputs and invalidate tactical context; game may continue running.",
    "pause_battle": "Ensure the battle is paused, using before/after visual verification; refuses unknown UI.",
    "resume_battle": "Ensure the battle is running, using visual verification; an already running battle is not toggled.",
    "start_battle": "Start from the MAA exercise formation screen only and verify the battle HUD; pauses after startup by default, without a frame-zero guarantee.",
    "load_copilot": "Validate an original MAA Copilot JSON document in an isolated no-device process and keep an immutable session revision. Does not execute it.",
    "start_copilot": "Run one loaded Copilot from a verified exercise formation. Owns device input until done or cancelled. Prepare the squad and confirm the stage in-game before starting.",
    "get_copilot_progress": "Read progress and, for hybrid runs, the native mailbox state/checkpoint. Announced actions are not verified successes.",
    "pause_copilot": "Request a hybrid safe-point handoff, stop Copilot polling, and visually pause the game before granting Agent control. Returns a checkpoint and new epoch.",
    "revise_copilot": "Atomically skip or replace unexecuted actions in a paused hybrid run using a checkpoint and plan revision. Does not restart the run.",
    "resume_copilot": "Validate a fresh observation and checkpoint, ensure the game is running, and return control to the same native Copilot stack.",
}


def input_schemas() -> dict[str, dict]:
    catalog = json.loads(
        files("maatactics").joinpath("tool-input-schemas.json").read_text(encoding="utf-8")
    )

    def expand(node: Any) -> Any:
        if isinstance(node, list):
            return [expand(value) for value in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return expand(catalog["$defs"][node["$ref"].split("/")[-1]])
        result = {
            key: expand(value)
            for key, value in node.items()
            if key not in {"allOf", "unevaluatedProperties"}
        }
        if "allOf" in node:
            properties: dict = {}
            required: list = []
            for base in expand(node["allOf"]):
                properties.update(base.get("properties", {}))
                required.extend(base.get("required", []))
            properties.update(result.get("properties", {}))
            required.extend(result.get("required", []))
            result.update(
                type="object", properties=properties, required=list(dict.fromkeys(required))
            )
        return result

    result = {}
    for name in DESCRIPTIONS:
        schema = expand(catalog["$defs"][name])
        schema.update({"type": "object", "additionalProperties": False})
        Draft202012Validator.check_schema(schema)
        result[name] = schema
    return result


def create_server(service: TacticsService | LocalClient) -> Server:
    schemas = input_schemas()

    async def resource(uri: str) -> tuple[str, str | bytes]:
        if isinstance(service, LocalClient):
            return await service.read_resource(uri)
        return service.read_resource(uri)

    async def list_tools(_context, _params):
        readonly = {
            "get_session_status",
            "get_screenshot",
            "get_battle_state",
            "get_operation",
            "list_operations",
            "get_copilot_progress",
            "get_deployable_operators",
            "get_deployed_operators",
            "get_operator_roster",
        }
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=name,
                    description=description,
                    input_schema=schemas[name],
                    output_schema={
                        "type": "object",
                        "properties": {"schema_version": {"type": "string"}},
                        "required": ["schema_version"],
                    },
                    annotations=types.ToolAnnotations(
                        read_only_hint=name in readonly,
                        destructive_hint=name
                        in {
                            "deploy_operator",
                            "retreat_operator",
                            "use_skill",
                            "start_game",
                            "start_battle",
                            "start_copilot",
                        },
                        idempotent_hint=name
                        in readonly
                        | {
                            "disconnect_device",
                            "stop_operations",
                            "cancel_operation",
                            "pause_battle",
                            "resume_battle",
                            "set_battle_speed",
                        },
                        open_world_hint=name not in readonly,
                    ),
                )
                for name, description in DESCRIPTIONS.items()
            ]
        )

    async def call_tool(_context, params):
        try:
            if params.name not in schemas:
                raise TacticsError("CAPABILITY_UNSUPPORTED", "Unknown tool")
            arguments = params.arguments or {}
            errors = list(Draft202012Validator(schemas[params.name]).iter_errors(arguments))
            if errors:
                raise TacticsError("INVALID_ARGUMENT", errors[0].message)
            data = await service.call(params.name, arguments)
            content: list = [
                types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))
            ]
            if params.name == "get_screenshot":
                _, png = await resource(data["image_uri"])
                content.append(
                    types.ImageContent(
                        type="image",
                        mime_type="image/png",
                        data=base64.b64encode(png).decode("ascii"),
                    )
                )
            return types.CallToolResult(content=content, structured_content=data)
        except TacticsError as error:
            data = {"schema_version": "1.0", "error": error.to_dict()}
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=json.dumps(data))],
                structured_content=data,
                is_error=True,
            )

    async def list_resources(_context, _params):
        resources = [
            types.Resource(name="about", uri="maatactics://about", mime_type="application/json")
        ]
        session_id = (
            (await service.call("get_session_status", {})).get("session_id")
            if isinstance(service, LocalClient)
            else service.current_session_id
        )
        if session_id:
            for endpoint in ("status", "state"):
                resources.append(
                    types.Resource(
                        name=endpoint,
                        mime_type="application/json",
                        uri=f"maatactics://sessions/{session_id}/{endpoint}",
                    )
                )
        return types.ListResourcesResult(resources=resources)

    async def list_templates(_context, _params):
        return types.ListResourceTemplatesResult(
            resource_templates=[
                types.ResourceTemplate(
                    name=name,
                    uri_template=uri,
                    mime_type=mime,
                )
                for name, uri, mime in (
                    (
                        "session_status",
                        "maatactics://sessions/{session_id}/status",
                        "application/json",
                    ),
                    (
                        "battle_state",
                        "maatactics://sessions/{session_id}/state",
                        "application/json",
                    ),
                    (
                        "copilot_document",
                        "maatactics://sessions/{session_id}/copilots/{copilot_id}.json",
                        "application/json",
                    ),
                    (
                        "hybrid_plan_revision",
                        "maatactics://sessions/{session_id}/runs/{run_id}/revisions/{revision}.json",
                        "application/json",
                    ),
                    (
                        "snapshot_metadata",
                        "maatactics://sessions/{session_id}/snapshots/{snapshot_id}.json",
                        "application/json",
                    ),
                    (
                        "snapshot_image",
                        "maatactics://sessions/{session_id}/snapshots/{snapshot_id}.png",
                        "image/png",
                    ),
                )
            ]
        )

    async def read_resource(_context, params):
        try:
            mime, value = await resource(str(params.uri))
        except TacticsError as error:
            raise MCPError(-32002, str(error), data=error.to_dict()) from None
        if isinstance(value, bytes):
            content = types.BlobResourceContents(
                uri=params.uri, mime_type=mime, blob=base64.b64encode(value).decode("ascii")
            )
        else:
            content = types.TextResourceContents(uri=params.uri, mime_type=mime, text=value)
        return types.ReadResourceResult(contents=[content])

    return Server(
        "maatactics-mcp",
        version=__version__,
        instructions="Use fresh screenshots, submit one action, query its operation, then verify screenshots. "
        "Game effect may remain unknown. Stopping inputs does not pause the game.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_resources=list_resources,
        on_list_resource_templates=list_templates,
        on_read_resource=read_resource,
        get_tool_input_schema=schemas.get,
    )


async def serve(service: TacticsService | LocalClient) -> None:
    server = create_server(service)
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
    finally:
        if isinstance(service, TacticsService):
            with anyio.CancelScope(shield=True):
                await service.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="MaaTactics local stdio MCP server")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--mock", action="store_true", help="Use generated fixtures; never opens a device"
    )
    mode.add_argument("--config", type=Path, help="Explicit local TOML device profiles")
    mode.add_argument("--attach", type=Path, help="Connect to a shared local service endpoint file")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    try:
        service = LocalClient(args.attach) if args.attach else create_service(args.config)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    asyncio.run(serve(service))


if __name__ == "__main__":
    main()
