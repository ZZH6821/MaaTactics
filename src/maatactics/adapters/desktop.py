"""Tk task console for the shared MaaTactics device session."""

import argparse
import asyncio
import io
import json
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from maatactics.adapters.local import DEFAULT_ENDPOINT, LocalClient
from maatactics.domain import TacticsError, new_id
from maatactics.session_coordinator import MAY_INPUT, TERMINAL

LABELS = {
    "no_session": "未连接",
    "connecting": "连接中",
    "connected": "已连接",
    "ready": "就绪",
    "executing": "执行中",
    "stopping": "正在停止",
    "needs_reobserve": "需要重新观察",
    "faulted": "会话故障",
    "closed": "已断开",
    "accepted": "已受理",
    "running": "执行中",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "timed_out": "超时",
    "connect_device": "连接设备",
    "start_game": "启动游戏",
    "load_copilot": "校验作业",
    "set_stage": "绑定关卡",
    "start_copilot": "Copilot 演习",
    "start_battle": "开始演习",
    "deploy_operator": "部署干员",
    "retreat_operator": "撤退干员",
    "use_skill": "释放技能",
    "pause_battle": "暂停战斗",
    "resume_battle": "继续战斗",
    "set_battle_speed": "调整倍率",
    "pause_copilot": "接管 Copilot",
    "revise_copilot": "修订作业",
    "resume_copilot": "恢复 Copilot",
    "stop_operations": "停止输入",
    "disconnect_device": "断开设备",
    "verified": "已验证",
    "unknown": "待确认",
    "agent": "手动 / Agent",
    "copilot": "Copilot",
    "handoff": "交接中",
    "none": "无",
}

CAPABILITIES = {
    "structured_vision": "战场识别",
    "coordinate_actions": "坐标动作",
    "named_actions": "按名称操作",
    "game_pause": "暂停 / 继续",
    "absolute_speed_control": "切换倍率",
    "exercise_start": "演习开战",
    "copilot": "Copilot",
    "hybrid_control": "混合接管",
}


def label(value: str) -> str:
    return LABELS.get(value, value)


class Desktop:
    def __init__(self, root: tk.Tk, client: LocalClient):
        self.root = root
        self.client = client
        self.open = True
        self.request_pending = False
        self.control_pending = False
        self.state: dict = {}
        self.session: dict = {}
        self.operations: dict[str, dict] = {}
        self.load_id: str | None = None
        self.document: dict = {}
        self.shot: dict = {}
        self.preview: ImageTk.PhotoImage | None = None
        self.profile = tk.StringVar()
        self.file_name = tk.StringVar(value="请选择作业 JSON")
        self.notice = tk.StringVar(value="正在连接本地服务…")
        self.summary = tk.StringVar()
        self.capabilities = tk.StringVar()
        self.run_hint = tk.StringVar()
        self.details = tk.StringVar(value="选择任务查看回执")

        root.title("MaaTactics · 任务台")
        root.geometry("1050x760")
        root.minsize(880, 690)
        root.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="MaaTactics 任务台", font=("TkDefaultFont", 16, "bold")).pack(
            anchor="w"
        )
        ttk.Label(frame, textvariable=self.summary, wraplength=960).pack(anchor="w", pady=(6, 12))

        top = ttk.Frame(frame)
        top.pack(fill="x")
        actions = ttk.Frame(top)
        actions.pack(side="left", fill="y", padx=(0, 14))
        device = ttk.LabelFrame(actions, text="设备", padding=10)
        device.pack(fill="x")
        self.profile_picker = ttk.Combobox(device, textvariable=self.profile, width=32)
        self.profile_picker.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 6))
        self.profile_picker.bind("<<ComboboxSelected>>", lambda _event: self.update_buttons())
        self.connect_button = self.button(device, "连接", lambda: self.connect("connect_device"))
        self.start_game_button = self.button(device, "启动游戏", lambda: self.connect("start_game"))
        self.disconnect_button = ttk.Button(
            device, text="断开", command=lambda: self.control("disconnect_device")
        )
        self.connect_button.grid(row=1, column=0, sticky="ew")
        self.start_game_button.grid(row=1, column=1, sticky="ew", padx=4)
        self.disconnect_button.grid(row=1, column=2, sticky="ew")

        copilot = ttk.LabelFrame(actions, text="Copilot 演习", padding=10)
        copilot.pack(fill="x", pady=8)
        ttk.Label(copilot, textvariable=self.file_name, wraplength=290).pack(anchor="w")
        self.load_button = ttk.Button(copilot, text="选择并校验作业…", command=self.pick_document)
        self.load_button.pack(fill="x", pady=(5, 4))
        row = ttk.Frame(copilot)
        row.pack(fill="x")
        self.bind_button = self.button(row, "绑定关卡", self.bind_stage)
        self.bind_button.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.run_button = ttk.Button(copilot, text="开始演习", command=self.confirm_run)
        self.run_button.pack(fill="x", pady=(4, 0))
        ttk.Label(copilot, textvariable=self.run_hint, wraplength=290).pack(anchor="w", pady=(5, 0))

        abilities = ttk.LabelFrame(actions, text="会话能力", padding=10)
        abilities.pack(fill="x")
        ttk.Label(abilities, textvariable=self.capabilities, wraplength=292).pack(anchor="w")

        capture = ttk.LabelFrame(top, text="设备截图", padding=8)
        capture.pack(side="left", fill="both", expand=True)
        self.preview_label = ttk.Label(capture, text="连接设备后可获取截图", anchor="center")
        self.preview_label.pack(fill="both", expand=True)
        buttons = ttk.Frame(capture)
        buttons.pack(fill="x", pady=(4, 0))
        self.shot_button = self.button(buttons, "刷新截图", self.capture)
        self.shot_button.pack(side="left")
        self.evidence_button = self.button(buttons, "查看所选任务截图", self.show_evidence)
        self.evidence_button.pack(side="left", padx=6)

        tasks = ttk.LabelFrame(frame, text="执行记录", padding=8)
        tasks.pack(fill="both", expand=True, pady=(10, 0))
        task_buttons = ttk.Frame(tasks)
        task_buttons.pack(fill="x", pady=(0, 5))
        self.cancel_button = ttk.Button(task_buttons, text="取消当前任务", command=self.cancel)
        self.cancel_button.pack(side="left")
        self.stop_button = ttk.Button(
            task_buttons, text="停止设备输入", command=lambda: self.control("stop_operations")
        )
        self.stop_button.pack(side="left", padx=6)
        table = ttk.Frame(tasks)
        table.pack(fill="both", expand=True)
        columns = ("kind", "source", "lifecycle", "effect", "time")
        self.tree = ttk.Treeview(
            table, columns=columns, show="headings", height=5, selectmode="browse"
        )
        for column, title, width in zip(
            columns,
            ("操作", "来源", "状态", "游戏效果", "提交时间"),
            (190, 90, 90, 110, 150),
            strict=True,
        ):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, minwidth=55)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self.update_details())
        ttk.Label(tasks, textvariable=self.details, wraplength=900).pack(anchor="w", pady=(4, 0))
        ttk.Label(frame, textvariable=self.notice, wraplength=900).pack(anchor="w", pady=(8, 0))
        self.update_buttons()

    def close(self) -> None:
        self.open = False

    def button(self, parent, text, action) -> ttk.Button:
        return ttk.Button(parent, text=text, command=lambda: self.submit(action))

    def submit(self, action, *, control: bool = False) -> None:
        flag = "control_pending" if control else "request_pending"
        if getattr(self, flag):
            return
        setattr(self, flag, True)
        self.update_buttons()

        async def run() -> None:
            try:
                await action()
            except (TacticsError, OSError, ValueError) as error:
                self.notice.set(
                    f"{error.code} · {error}" if isinstance(error, TacticsError) else str(error)
                )
            finally:
                setattr(self, flag, False)
                if self.open:
                    self.update_buttons()

        asyncio.create_task(run())

    def active(self) -> dict:
        return self.operations.get(self.session.get("active_operation_id"), {})

    def selected(self) -> dict:
        selection = self.tree.selection()
        if selection:
            return self.operations.get(selection[0], {})
        return self.active() or next(iter(self.operations.values()), {})

    def stage_matches(self) -> bool:
        stage = self.session.get("stage") or {}
        name = self.document.get("stage_name")
        return bool(
            name and name in (stage.get("stage_id"), stage.get("code"), stage.get("level_id"))
        )

    def update_buttons(self) -> None:
        status = self.session.get("status", "no_session")
        profiles = self.state.get("profiles", {})
        has_session = status not in {"no_session", "closed"}
        connected = self.session.get("connected", False)
        same_profile = self.profile.get() == self.session.get("device_profile")
        current = self.active()
        occupied = self.session.get("active_operation_id") or status in {"connecting", "stopping"}
        idle = bool(
            connected and not occupied and not self.request_pending and not self.control_pending
        )
        can_start = profiles.get(self.profile.get(), False) and (
            not has_session
            or (idle and same_profile and self.session["capabilities"]["game_startup"])
        )
        can_copilot = self.session.get("capabilities", {}).get("copilot", False)
        bound = self.stage_matches()
        can_launch = (
            idle
            and can_copilot
            and bound
            and self.shot.get("exercise_formation_verified")
            and self.shot.get("session_id") == self.session.get("session_id")
            and self.shot.get("epoch") == self.session.get("epoch")
        )
        if not connected:
            hint = "请先连接设备。"
        elif occupied:
            hint = "设备正由当前任务占用。"
        elif self.request_pending or self.control_pending:
            hint = "正在提交操作…"
        elif not can_copilot:
            hint = "运行需要支持输入保护的 battle-v1。"
        elif not self.document:
            hint = "请选择并校验作业。"
        elif not bound:
            hint = "请绑定作业所需的关卡。"
        elif not can_launch:
            hint = "请打开演习编队画面并刷新截图。"
        else:
            hint = "请核对当前关卡和编队。"
        self.run_hint.set(hint)
        ref = self.selected()
        self.profile_picker.configure(state="disabled" if self.request_pending else "readonly")
        conditions = {
            self.connect_button: not has_session
            and self.profile.get() in profiles
            and not self.request_pending,
            self.start_game_button: can_start and not self.request_pending,
            self.disconnect_button: has_session
            and not self.control_pending
            and status != "stopping",
            self.load_button: idle,
            self.bind_button: idle and can_copilot and bool(self.document) and not bound,
            self.run_button: can_launch,
            self.shot_button: idle,
            self.evidence_button: not self.request_pending
            and bool(ref.get("after_snapshot_id") or ref.get("before_snapshot_id")),
            self.cancel_button: bool(current)
            and current.get("lifecycle") not in TERMINAL
            and not self.control_pending
            and status != "stopping",
            self.stop_button: has_session and not self.control_pending and status != "stopping",
        }
        for widget, available in conditions.items():
            widget.configure(state="normal" if available else "disabled")

    def update_details(self) -> None:
        operation = self.selected()
        if not operation:
            self.details.set("选择任务查看回执")
        else:
            error = operation.get("error") or {}
            progress = (operation.get("result") or {}).get("progress", {})
            action = progress.get("last_announced_action") or {}
            values = [f"{label(operation['kind'])} · {label(operation['lifecycle'])}"]
            if error:
                values.append(f"{error['code']} · {error['message']}")
            if action:
                values.append(
                    f"最近报告的动作 {action.get('action', '')} {action.get('target', '')}"
                )
            if (operation.get("result") or {}).get("new_inputs_stopped"):
                values.append("设备输入已停止，游戏可能仍在运行")
            self.details.set("  |  ".join(values))
        self.update_buttons()

    def render(self, state: dict) -> None:
        session = state["session"]
        old_id = self.session.get("session_id")
        self.state = state
        self.session = session
        if old_id != session.get("session_id"):
            self.document = {}
            self.load_id = None
            self.shot = {}
            self.preview = None
            self.preview_label.configure(image="", text="刷新截图以查看当前设备画面")
            self.file_name.set("请选择作业 JSON")
        profiles = state["profiles"]
        self.profile_picker.configure(values=list(profiles))
        if self.profile.get() not in profiles and profiles:
            self.profile.set(session.get("device_profile") or next(iter(profiles)))
        stage = session.get("stage") or {}
        owner = label(session.get("control_owner", "none"))
        status = label(session["status"])
        self.summary.set(
            f"{status}   |   设备 {session.get('device_profile', '—')}   |   "
            f"关卡 {stage.get('stage_id', '—')}   |   控制权 {owner}"
        )
        caps = session.get("capabilities", {})
        if session.get("connected"):
            supported = [title for key, title in CAPABILITIES.items() if caps.get(key)]
            unavailable = [title for key, title in CAPABILITIES.items() if not caps.get(key)]
            startup = "可用" if caps.get("game_startup") else "当前配置不支持"
            roster = "\n干员名单可通过 MCP 离线读取" if state["roster_storage"] else ""
            self.capabilities.set(
                f"可用  截图、{'、'.join(supported) or '设备连接'}\n"
                f"运行时未提供  {'、'.join(unavailable) or '无'}\n启动游戏  {startup}{roster}"
            )
        else:
            self.capabilities.set("连接设备后检查运行时能力。")

        operations = {op["operation_id"]: op for op in state["operations"]}
        for item in self.tree.get_children():
            if item not in operations:
                self.tree.delete(item)
        for position, (key, op) in enumerate(operations.items()):
            values = (
                label(op["kind"]),
                "GUI" if op["source"] == "gui" else "Agent / MCP",
                label(op["lifecycle"]),
                label(op["game_effect"]) if op["kind"] in MAY_INPUT else "—",
                datetime.fromisoformat(op["accepted_at"]).astimezone().strftime("%m-%d %H:%M:%S"),
            )
            if self.tree.exists(key):
                self.tree.move(key, "", position)
                self.tree.item(key, values=values)
            else:
                self.tree.insert("", position, iid=key, values=values)
        self.operations = operations
        if (
            self.load_id
            and (loaded := operations.get(self.load_id))
            and loaded["lifecycle"] in TERMINAL
        ):
            self.load_id = None
            if loaded["lifecycle"] == "completed" and loaded["session_id"] == session.get(
                "session_id"
            ):
                self.document = loaded["result"]
                self.file_name.set(f"已校验 · {self.document['stage_name']}")
                self.notice.set("绑定关卡后，在游戏内准备演习编队，再刷新截图。")
            else:
                self.file_name.set("校验未完成，请重新选择作业")
                self.notice.set(
                    (loaded.get("error") or {}).get("message", label(loaded["lifecycle"]))
                )
        self.update_details()

    def context(self) -> dict:
        return {"session_id": self.session["session_id"], "epoch": self.session["epoch"]}

    async def call(self, kind: str, args: dict) -> dict:
        receipt = await self.client.call(kind, args)
        if "lifecycle" in receipt:
            self.notice.set(f"{label(receipt['kind'])} · {label(receipt['lifecycle'])}")
            try:
                self.render(await self.client.request("desktop_status"))
            except TacticsError:
                # Preserve the accepted receipt if the separate status read fails.
                pass
        return receipt

    async def connect(self, kind: str) -> None:
        await self.call(kind, {"device_profile": self.profile.get(), "request_id": new_id("gui")})

    def control(self, kind: str) -> None:
        args = {"session_id": self.session["session_id"]}
        self.submit(lambda: self.call(kind, args), control=True)

    def cancel(self) -> None:
        operation = self.active()
        if operation:
            args = {
                "session_id": operation["session_id"],
                "operation_id": operation["operation_id"],
            }
            self.submit(lambda: self.call("cancel_operation", args), control=True)

    def pick_document(self) -> None:
        context = self.context()
        path = filedialog.askopenfilename(
            parent=self.root, title="选择 Copilot 作业", filetypes=[("作业 JSON", "*.json")]
        )
        if not path:
            return

        async def load() -> None:
            with Path(path).open("rb") as file:
                encoded = file.read(2 * 1024 * 1024 + 1)
            if len(encoded) > 2 * 1024 * 1024:
                raise ValueError("作业文件超过 2 MiB")
            document = json.loads(encoded.decode("utf-8-sig"))
            self.document = {}
            self.file_name.set(Path(path).name)
            receipt = await self.call(
                "load_copilot", {**context, "document": document, "request_id": new_id("gui")}
            )
            self.load_id = receipt["operation_id"]

        self.submit(load)

    async def bind_stage(self) -> None:
        await self.call(
            "set_stage",
            {
                **self.context(),
                "stage_name": self.document["stage_name"],
                "request_id": new_id("gui"),
            },
        )

    def confirm_run(self) -> None:
        context = self.context()
        document = self.document
        if not messagebox.askokcancel(
            "开始 Copilot 演习",
            f"请核对实际关卡 {document['stage_name']} 与演习编队。\n确认后将开始一次演习。",
            parent=self.root,
        ):
            return

        async def start() -> None:
            shot = await self.capture(context)
            if not shot["exercise_formation_verified"]:
                raise TacticsError("COPILOT_START_PRECONDITION", "请在游戏中打开演习编队画面。")
            await self.call(
                "start_copilot",
                {
                    **context,
                    "copilot_id": document["copilot_id"],
                    "expected_snapshot_id": shot["snapshot_id"],
                    "request_id": new_id("gui"),
                },
            )

        self.submit(start)

    async def capture(self, context: dict | None = None) -> dict:
        shot = await self.client.call("get_screenshot", context or self.context())
        await self.display_image(shot["image_uri"])
        self.shot = shot
        self.notice.set(
            "已识别演习编队"
            if shot["exercise_formation_verified"]
            else "截图已更新，当前画面未识别为演习编队。"
        )
        return shot

    async def show_evidence(self) -> None:
        operation = self.selected()
        self.shot = {}
        snapshot = operation.get("after_snapshot_id") or operation["before_snapshot_id"]
        await self.display_image(
            f"maatactics://sessions/{operation['session_id']}/snapshots/{snapshot}.png"
        )

    async def display_image(self, uri: str) -> None:
        _, content = await self.client.read_resource(uri)
        with Image.open(io.BytesIO(content)) as image:
            image.thumbnail((500, 282))
            self.preview = ImageTk.PhotoImage(image)
        self.preview_label.configure(image=self.preview, text="")

    async def poll(self) -> None:
        while self.open:
            try:
                state = await self.client.request("desktop_status")
                if not self.state:
                    self.notice.set("本地服务已连接。")
                self.render(state)
            except TacticsError as error:
                if error.code != "RATE_LIMITED":
                    self.notice.set(f"连接本地服务失败 · {error}")
                    self.state = {}
                    self.session = {}
                    self.summary.set("本地服务未连接")
                    self.update_buttons()
            await asyncio.sleep(0.75)


async def run(endpoint: Path) -> None:
    root = tk.Tk()
    desktop = Desktop(root, LocalClient(endpoint, source="gui"))
    poll = asyncio.create_task(desktop.poll())
    try:
        while desktop.open:
            root.update()
            if poll.done():
                poll.result()
            await asyncio.sleep(0.03)
    finally:
        poll.cancel()
        root.destroy()


def main() -> None:
    parser = argparse.ArgumentParser(description="MaaTactics desktop task console")
    parser.add_argument("--endpoint", type=Path, default=DEFAULT_ENDPOINT)
    args = parser.parse_args()
    asyncio.run(run(args.endpoint))


if __name__ == "__main__":
    main()
