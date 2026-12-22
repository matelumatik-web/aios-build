#!/usr/bin/env python3
"""
AI OS Core Agent
Main AI assistant daemon with tool plugin system
"""
import asyncio
import json
import logging
import os
import signal
import sqlite3
import subprocess
import sys
import uuid
from abc import ABC, abstractmethod
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Set
import aiosqlite
import aiohttp
from pydantic import BaseModel, Field

# ──────────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────────
@dataclass
class Config:
    # Paths
    data_dir: Path = Path("/var/lib/aios")
    config_dir: Path = Path("/etc/aios")
    models_dir: Path = Path("/var/lib/aios/models")
    cache_dir: Path = Path("/var/lib/aios/cache")

    # LLM
    ollama_host: str = "http://localhost:11434"
    local_model: str = "qwen2.5:7b-instruct-q4_K_M"
    cloud_model: str = "gpt-4o"
    cloud_api_key: str = ""  # Set via env or first boot

    # Voice
    wake_word: str = "компьютер"
    stt_model: str = "base"
    tts_voice: str = "ru_RU-irina-medium"

    # Memory
    memory_db: Path = Path("/var/lib/aios/memory/aios.db")
    vector_dim: int = 768
    max_context_tokens: int = 8192

    # Security
    policy_file: Path = Path("/etc/aios/policy.yaml")
    sandbox_enabled: bool = True

    # Background tasks
    background_only_on_ac: bool = True

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        # Override from env
        for key in dir(cfg):
            if not key.startswith("_"):
                env_key = f"AIOS_{key.upper()}"
                if env_key in os.environ:
                    setattr(cfg, key, type(getattr(cfg, key))(os.environ[env_key]))
        return cfg


CONFIG = Config.load()

# ──────────────────────────────────────────────
# Logging
# ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(CONFIG.data_dir / "logs" / "agent.log"),
    ],
)
logger = logging.getLogger("aios.agent")

# ──────────────────────────────────────────────
# Data Models
# ──────────────────────────────────────────────
class ActionType(Enum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


class ToolResult(BaseModel):
    success: bool
    output: str = ""
    error: str = ""
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ToolCall(BaseModel):
    tool: str
    args: Dict[str, Any]
    call_id: str = Field(default_factory=lambda: str(uuid.uuid4()))


class ConversationMessage(BaseModel):
    role: str  # user, assistant, tool, system
    content: str
    tool_calls: List[ToolCall] = Field(default_factory=list)
    tool_call_id: Optional[str] = None
    timestamp: datetime = Field(default_factory=datetime.now)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class PolicyRule(BaseModel):
    tool: str
    pattern: str = "*"
    action: ActionType = ActionType.ASK
    reason: str = ""


# ──────────────────────────────────────────────
# Tool Interface
# ──────────────────────────────────────────────
class Tool(ABC):
    name: str
    description: str
    parameters: Dict[str, Any]  # JSON Schema
    requires_confirmation: bool = False
    danger_level: int = 0  # 0=safe, 1=caution, 2=dangerous

    @abstractmethod
    async def execute(self, args: Dict[str, Any]) -> ToolResult:
        pass

    def to_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


# ──────────────────────────────────────────────
# Built-in Tools
# ──────────────────────────────────────────────
class TerminalTool(Tool):
    name = "terminal"
    description = "Execute shell commands in a controlled environment"
    parameters = {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "Command to execute"},
            "cwd": {"type": "string", "description": "Working directory", "default": "/home/aios"},
            "timeout": {"type": "integer", "description": "Timeout in seconds", "default": 30},
            "env": {"type": "object", "description": "Environment variables"},
        },
        "required": ["command"],
    }
    danger_level = 1

    async def execute(self, args: Dict[str, Any]) -> ToolResult:
        cmd = args["command"]
        cwd = args.get("cwd", "/home/aios")
        timeout = args.get("timeout", 30)
        env = {**os.environ, **(args.get("env", {}))}

        try:
            proc = await asyncio.create_subprocess_shell(
                cmd,
                cwd=cwd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            return ToolResult(
                success=proc.returncode == 0,
                output=stdout.decode("utf-8", errors="replace"),
                error=stderr.decode("utf-8", errors="replace"),
                metadata={"returncode": proc.returncode},
            )
        except asyncio.TimeoutError:
            return ToolResult(success=False, error=f"Command timed out after {timeout}s")
        except Exception as e:
            return ToolResult(success=False, error=str(e))


class FileTool(Tool):
    name = "file"
    description = "Read, write, list, and manipulate files"
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["read", "write", "append", "list", "delete", "mkdir", "stat"]},
            "path": {"type": "string"},
            "content": {"type": "string", "description": "Content for write/append"},
            "encoding": {"type": "string", "default": "utf-8"},
        },
        "required": ["action", "path"],
    }
    danger_level = 1

    async def execute(self, args: Dict[str, Any]) -> ToolResult:
        action = args["action"]
        path = Path(args["path"]).expanduser().resolve()
        content = args.get("content", "")
        encoding = args.get("encoding", "utf-8")

        # Safety: restrict to allowed paths
        allowed = [Path("/home/aios"), Path("/opt/aios"), Path("/var/lib/aios"), Path("/tmp")]
        if not any(path.is_relative_to(a) for a in allowed):
            return ToolResult(success=False, error=f"Path not allowed: {path}")

        try:
            if action == "read":
                return ToolResult(success=True, output=path.read_text(encoding=encoding))
            elif action == "write":
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding=encoding)
                return ToolResult(success=True, output=f"Written {len(content)} bytes")
            elif action == "append":
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(path.read_text(encoding=encoding) + content, encoding=encoding)
                return ToolResult(success=True, output="Appended")
            elif action == "list":
                items = [{"name": p.name, "type": "dir" if p.is_dir() else "file", "size": p.stat().st_size} for p in path.iterdir()]
                return ToolResult(success=True, output=json.dumps(items))
            elif action == "delete":
                if path.is_dir():
                    path.rmdir()
                else:
                    path.unlink()
                return ToolResult(success=True, output="Deleted")
            elif action == "mkdir":
                path.mkdir(parents=True, exist_ok=True)
                return ToolResult(success=True, output="Directory created")
            elif action == "stat":
                st = path.stat()
                return ToolResult(success=True, output=json.dumps({
                    "size": st.st_size, "mtime": st.st_mtime, "mode": oct(st.st_mode),
                    "is_dir": path.is_dir(), "is_file": path.is_file()
                }))
        except Exception as e:
            return ToolResult(success=False, error=str(e))


class PackageTool(Tool):
    name = "package"
    description = "Install, remove, and manage Debian packages"
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["install", "remove", "update", "search", "list"]},
            "packages": {"type": "array", "items": {"type": "string"}},
            "force": {"type": "boolean", "default": False},
        },
        "required": ["action"],
    }
    danger_level = 2
    requires_confirmation = True

    async def execute(self, args: Dict[str, Any]) -> ToolResult:
        action = args["action"]
        pkgs = args.get("packages", [])
        force = args.get("force", False)

        try:
            if action == "update":
                proc = await asyncio.create_subprocess_exec(
                    "apt-get", "update", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                await proc.communicate()
                return ToolResult(success=True, output="Package lists updated")

            elif action == "install":
                cmd = ["apt-get", "install", "-y"]
                if force:
                    cmd.append("--force-yes")
                cmd.extend(pkgs)
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                stdout, stderr = await proc.communicate()
                return ToolResult(success=proc.returncode == 0, output=stdout.decode(), error=stderr.decode())

            elif action == "remove":
                proc = await asyncio.create_subprocess_exec(
                    "apt-get", "remove", "-y", *pkgs,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                stdout, stderr = await proc.communicate()
                return ToolResult(success=proc.returncode == 0, output=stdout.decode(), error=stderr.decode())

            elif action == "search":
                proc = await asyncio.create_subprocess_exec(
                    "apt-cache", "search", *pkgs,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                stdout, stderr = await proc.communicate()
                return ToolResult(success=True, output=stdout.decode())

            elif action == "list":
                proc = await asyncio.create_subprocess_exec(
                    "dpkg", "-l", *pkgs,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                stdout, stderr = await proc.communicate()
                return ToolResult(success=True, output=stdout.decode())

        except Exception as e:
            return ToolResult(success=False, error=str(e))


class SystemdTool(Tool):
    name = "systemd"
    description = "Manage systemd services"
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["start", "stop", "restart", "enable", "disable", "status", "logs"]},
            "service": {"type": "string"},
            "lines": {"type": "integer", "default": 50},
        },
        "required": ["action", "service"],
    }
    danger_level = 1

    async def execute(self, args: Dict[str, Any]) -> ToolResult:
        action = args["action"]
        service = args["service"]
        lines = args.get("lines", 50)

        try:
            if action == "logs":
                proc = await asyncio.create_subprocess_exec(
                    "journalctl", "-u", service, "-n", str(lines), "--no-pager",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
            else:
                proc = await asyncio.create_subprocess_exec(
                    "systemctl", action, service,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
            stdout, stderr = await proc.communicate()
            return ToolResult(success=proc.returncode == 0, output=stdout.decode(), error=stderr.decode())
        except Exception as e:
            return ToolResult(success=False, error=str(e))


class MouseKeyboardTool(Tool):
    name = "input"
    description = "Simulate mouse and keyboard input"
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["click", "move", "type", "key", "scroll", "drag"]},
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
            "text": {"type": "string"},
            "keys": {"type": "array", "items": {"type": "string"}},
            "dx": {"type": "integer"},
            "dy": {"type": "integer"},
        },
        "required": ["action"],
    }
    danger_level = 2
    requires_confirmation = True

    async def execute(self, args: Dict[str, Any]) -> ToolResult:
        # Uses ydotool for Wayland-compatible input
        action = args["action"]
        try:
            if action == "click":
                cmd = ["ydotool", "click", args.get("button", "left")]
            elif action == "move":
                cmd = ["ydotool", "mousemove", str(args["x"]), str(args["y"])]
            elif action == "type":
                cmd = ["ydotool", "type", args["text"]]
            elif action == "key":
                cmd = ["ydotool", "key", "+".join(args["keys"])]
            elif action == "scroll":
                cmd = ["ydotool", "scroll", str(args.get("dx", 0)), str(args.get("dy", 0))]
            elif action == "drag":
                cmd = ["ydotool", "mousedown", args.get("button", "left"),
                       "mousemove", str(args["x"]), str(args["y"]), "mouseup", args.get("button", "left")]
            else:
                return ToolResult(success=False, error=f"Unknown action: {action}")

            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await proc.communicate()
            return ToolResult(success=proc.returncode == 0, output=stdout.decode(), error=stderr.decode())
        except Exception as e:
            return ToolResult(success=False, error=str(e))


class ScreenshotTool(Tool):
    name = "screenshot"
    description = "Take screenshots and analyze with VLM"
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["capture", "analyze"]},
            "region": {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}, "w": {"type": "integer"}, "h": {"type": "integer"}}},
            "prompt": {"type": "string", "description": "Question for VLM analysis"},
        },
        "required": ["action"],
    }
    danger_level = 0

    async def execute(self, args: Dict[str, Any]) -> ToolResult:
        action = args["action"]
        try:
            if action == "capture":
                region = args.get("region")
                if region:
                    cmd = ["grim", "-g", f"{region['x']},{region['y']} {region['w']}x{region['h']}", "-"]
                else:
                    cmd = ["grim", "-"]
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                stdout, stderr = await proc.communicate()
                if proc.returncode == 0:
                    # Save to temp file
                    import tempfile
                    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                        f.write(stdout)
                        return ToolResult(success=True, output=f.name, metadata={"size": len(stdout)})
                return ToolResult(success=False, error=stderr.decode())

            elif action == "analyze":
                # Would call local VLM (llava/qwen2-vl)
                return ToolResult(success=False, error="VLM analysis not yet implemented")

        except Exception as e:
            return ToolResult(success=False, error=str(e))


class WebSearchTool(Tool):
    name = "web_search"
    description = "Search the web (requires internet)"
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer", "default": 5},
        },
        "required": ["query"],
    }
    danger_level = 0

    async def execute(self, args: Dict[str, Any]) -> ToolResult:
        # Placeholder - would integrate with search API
        return ToolResult(success=False, error="Web search not configured")


# ──────────────────────────────────────────────
# Policy Engine
# ──────────────────────────────────────────────
class PolicyEngine:
    def __init__(self, policy_file: Path):
        self.policy_file = policy_file
        self.rules: List[PolicyRule] = []
        self.load()

    def load(self):
        if self.policy_file.exists():
            import yaml
            with open(self.policy_file) as f:
                data = yaml.safe_load(f) or {}
            self.rules = [PolicyRule(**r) for r in data.get("rules", [])]
        else:
            self.default_rules()
            self.save()

    def default_rules(self):
        self.rules = [
            PolicyRule(tool="terminal", pattern="*", action=ActionType.ASK, reason="Command execution requires confirmation"),
            PolicyRule(tool="file", pattern="write|delete", action=ActionType.ASK, reason="File modification requires confirmation"),
            PolicyRule(tool="package", pattern="*", action=ActionType.ASK, reason="Package changes require confirmation"),
            PolicyRule(tool="systemd", pattern="*", action=ActionType.ASK, reason="Service changes require confirmation"),
            PolicyRule(tool="input", pattern="*", action=ActionType.ASK, reason="Input simulation requires confirmation"),
            PolicyRule(tool="screenshot", pattern="*", action=ActionType.ALLOW, reason="Screenshots are safe"),
            PolicyRule(tool="web_search", pattern="*", action=ActionType.ALLOW, reason="Web search is read-only"),
        ]

    def save(self):
        import yaml
        self.policy_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.policy_file, "w") as f:
            yaml.safe_dump({"rules": [r.model_dump() for r in self.rules]}, f)

    def check(self, tool: str, args: Dict[str, Any]) -> ActionType:
        for rule in self.rules:
            if rule.tool == tool or rule.tool == "*":
                # Simple pattern match on action for file tool
                if rule.pattern == "*" or (tool == "file" and args.get("action") in rule.pattern.split("|")):
                    return rule.action
        return ActionType.ASK  # Default: ask


# ──────────────────────────────────────────────
# Memory System (SQLite + Vector)
# ──────────────────────────────────────────────
class Memory:
    def __init__(self, db_path: Path, vector_dim: int = 768):
        self.db_path = db_path
        self.vector_dim = vector_dim
        self._init_db()

    def _init_db(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    session_id TEXT,
                    role TEXT,
                    content TEXT,
                    metadata TEXT,
                    embedding BLOB,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_conv_session ON conversations(session_id);
                CREATE INDEX IF NOT EXISTS idx_conv_created ON conversations(created_at);

                CREATE TABLE IF NOT EXISTS facts (
                    id TEXT PRIMARY KEY,
                    key TEXT UNIQUE,
                    value TEXT,
                    confidence REAL DEFAULT 1.0,
                    source TEXT,
                    embedding BLOB,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_facts_key ON facts(key);

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    description TEXT,
                    status TEXT DEFAULT 'pending',
                    result TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

    async def add_message(self, msg: ConversationMessage, session_id: str, embedding: Optional[bytes] = None):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO conversations (id, session_id, role, content, metadata, embedding)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (str(uuid.uuid4()), session_id, msg.role, msg.content,
                 json.dumps(msg.metadata), embedding)
            )
            await db.commit()

    async def get_context(self, session_id: str, limit: int = 20) -> List[ConversationMessage]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT * FROM conversations WHERE session_id = ? ORDER BY created_at DESC LIMIT ?""",
                (session_id, limit)
            )
            rows = await cursor.fetchall()
            return [ConversationMessage(role=r["role"], content=r["content"],
                                        metadata=json.loads(r["metadata"] or "{}"))
                    for r in reversed(rows)]

    async def set_fact(self, key: str, value: str, confidence: float = 1.0, source: str = "user"):
        import uuid
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO facts (id, key, value, confidence, source, updated_at)
                   VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)""",
                (str(uuid.uuid4()), key, value, confidence, source)
            )
            await db.commit()

    async def get_fact(self, key: str) -> Optional[str]:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT value FROM facts WHERE key = ?", (key,))
            row = await cursor.fetchone()
            return row[0] if row else None


# ──────────────────────────────────────────────
# LLM Client
# ──────────────────────────────────────────────
class LLMClient:
    def __init__(self, config: Config):
        self.config = config
        self.session: Optional[aiohttp.ClientSession] = None

    async def __aenter__(self):
        self.session = aiohttp.ClientSession()
        return self

    async def __aexit__(self, *args):
        if self.session:
            await self.session.close()

    async def chat(self, messages: List[Dict[str, str]], tools: List[Dict], model: Optional[str] = None) -> Dict:
        model = model or self.config.local_model
        url = f"{self.config.ollama_host}/api/chat"

        payload = {
            "model": model,
            "messages": messages,
            "tools": tools,
            "stream": False,
            "options": {
                "temperature": 0.3,
                "top_p": 0.9,
                "num_ctx": self.config.max_context_tokens,
            }
        }

        async with self.session.post(url, json=payload) as resp:
            if resp.status != 200:
                raise RuntimeError(f"LLM error: {resp.status} - {await resp.text()}")
            return await resp.json()

    async def generate(self, prompt: str, model: Optional[str] = None) -> str:
        model = model or self.config.local_model
        url = f"{self.config.ollama_host}/api/generate"
        payload = {"model": model, "prompt": prompt, "stream": False}
        async with self.session.post(url, json=payload) as resp:
            if resp.status != 200:
                raise RuntimeError(f"LLM error: {resp.status}")
            data = await resp.json()
            return data.get("response", "")


# ──────────────────────────────────────────────
# Main Agent
# ──────────────────────────────────────────────
class AIOSAgent:
    def __init__(self, config: Config = CONFIG):
        self.config = config
        self.tools: Dict[str, Tool] = {}
        self.policy = PolicyEngine(config.policy_file)
        self.memory = Memory(config.memory_db, config.vector_dim)
        self.llm: Optional[LLMClient] = None
        self.session_id = str(uuid.uuid4())
        self.running = False
        self._register_builtin_tools()

    def _register_builtin_tools(self):
        for tool_cls in [TerminalTool, FileTool, PackageTool, SystemdTool,
                         MouseKeyboardTool, ScreenshotTool, WebSearchTool]:
            tool = tool_cls()
            self.tools[tool.name] = tool
            logger.info(f"Registered tool: {tool.name}")

    def register_tool(self, tool: Tool):
        self.tools[tool.name] = tool
        logger.info(f"Registered custom tool: {tool.name}")

    def get_tool_schemas(self) -> List[Dict]:
        return [t.to_schema() for t in self.tools.values()]

    async def execute_tool(self, call: ToolCall) -> ToolResult:
        tool = self.tools.get(call.tool)
        if not tool:
            return ToolResult(success=False, error=f"Unknown tool: {call.tool}")

        # Policy check
        action = self.policy.check(call.tool, call.args)
        if action == ActionType.DENY:
            return ToolResult(success=False, error=f"Denied by policy: {call.tool}")
        elif action == ActionType.ASK:
            # In real implementation, would ask user via voice/GUI
            # For now, log and allow with warning
            logger.warning(f"Policy ASK for {call.tool} - auto-allowing in daemon mode")
            # return ToolResult(success=False, error=f"Requires confirmation: {call.tool}")

        return await tool.execute(call.args)

    async def process(self, user_input: str) -> AsyncGenerator[str, None]:
        """Process user input, yield response chunks"""
        # Add to memory
        user_msg = ConversationMessage(role="user", content=user_input)
        await self.memory.add_message(user_msg, self.session_id)

        # Get conversation context
        context = await self.memory.get_context(self.session_id, limit=10)

        # Build messages for LLM
        messages = [
            {"role": "system", "content": self._system_prompt()},
        ]
        for msg in context:
            messages.append({"role": msg.role, "content": msg.content})

        messages.append({"role": "user", "content": user_input})

        # Call LLM
        async with LLMClient(self.config) as llm:
            self.llm = llm
            response = await llm.chat(messages, self.get_tool_schemas())

        # Handle tool calls
        if "tool_calls" in response.get("message", {}):
            for tc in response["message"]["tool_calls"]:
                call = ToolCall(tool=tc["function"]["name"], args=json.loads(tc["function"]["arguments"]))
                result = await self.execute_tool(call)

                # Add tool result to conversation
                tool_msg = ConversationMessage(
                    role="tool", content=result.output or result.error,
                    tool_call_id=call.call_id, metadata=result.metadata
                )
                await self.memory.add_message(tool_msg, self.session_id)

                # Recursive call for multi-step
                async for chunk in self.process(f"Tool {call.tool} returned: {result.output[:500]}"):
                    yield chunk
        else:
            content = response.get("message", {}).get("content", "")
            if content:
                assistant_msg = ConversationMessage(role="assistant", content=content)
                await self.memory.add_message(assistant_msg, self.session_id)
                yield content

    def _system_prompt(self) -> str:
        return f"""You are AI OS, a personal AI assistant running on the user's computer.
You have full control over the system through tools.
Current session: {self.session_id}
Current user: aios
System: Debian 13 (AI OS) on Acer Nitro V15 (i5-13420H, 16GB, RTX 3050)

Guidelines:
- Be concise, practical, and proactive
- Explain what you're doing before dangerous actions
- Use tools to accomplish tasks, not just describe them
- Remember user preferences and facts across sessions
- Ask for clarification when ambiguous
- Prefer local execution over cloud when possible

Available tools: {', '.join(self.tools.keys())}"""


# ──────────────────────────────────────────────
# CLI Entry Point
# ──────────────────────────────────────────────
async def main():
    import argparse
    parser = argparse.ArgumentParser(description="AI OS Agent")
    parser.add_argument("--daemon", action="store_true", help="Run as daemon")
    parser.add_argument("--query", type=str, help="Single query mode")
    parser.add_argument("--config", type=Path, help="Config file")
    args = parser.parse_args()

    agent = AIOSAgent()

    if args.query:
        print(f"Query: {args.query}")
        async for chunk in agent.process(args.query):
            print(chunk, end="", flush=True)
        print()
    elif args.daemon:
        logger.info("Starting AI OS Agent daemon...")
        # Daemon mode - would integrate with voice/GUI
        # For now, just keep alive
        try:
            while True:
                await asyncio.sleep(3600)
        except KeyboardInterrupt:
            logger.info("Shutting down...")
    else:
        # Interactive mode
        print("AI OS Agent - Interactive Mode (Ctrl+C to exit)")
        while True:
            try:
                user_input = input("\n> ").strip()
                if not user_input:
                    continue
                if user_input.lower() in ("exit", "quit", "bye"):
                    break
                async for chunk in agent.process(user_input):
                    print(chunk, end="", flush=True)
                print()
            except KeyboardInterrupt:
                break
            except EOFError:
                break


if __name__ == "__main__":
    asyncio.run(main())