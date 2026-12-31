"""The sandbox worker: ``python -I -m stonks.sandbox.worker``.

Started by :class:`~stonks.sandbox.subprocess.SubprocessSandbox` with a
scrubbed environment. It reads the boot message, locks itself down
(:mod:`stonks.sandbox.guard`), then runs the user module and answers calls
until its input closes. Only JSON goes back to the server.
"""

from __future__ import annotations

import base64
import copy
import dataclasses
import inspect
import os
import pickle
import sys
import types
from pathlib import Path
from typing import IO, Any

from stonks.sandbox import guard, kernel, wire

_USER_NAMESPACE = "stonks_user_strategies"
_MAX_REQUEST_BYTES = 1 << 31


#: Stonks' own code: a ValueError or TypeError raised there is a check that
#: refused the strategy, with a message written for people.
_STONKS_ROOT = str(Path(__file__).resolve().parents[1]) + os.sep


def _failure(exc: BaseException, module_file: str | None) -> dict[str, Any]:
    """How a raised ``exc`` goes to the server: its type and text, the line
    of the user module it came from, and whether a Stonks check raised it."""
    line: int | None = None
    last = ""
    tb = exc.__traceback__
    while tb is not None:
        last = tb.tb_frame.f_code.co_filename
        if module_file is not None and last == module_file:
            line = tb.tb_lineno
        tb = tb.tb_next
    if isinstance(exc, SyntaxError) and exc.filename == module_file:
        line = exc.lineno
    return {
        "ok": False,
        "error_type": type(exc).__name__,
        "message": str(exc),
        "line": line,
        "rule": type(exc) in (ValueError, TypeError) and last.startswith(_STONKS_ROOT),
    }


class _Worker:
    def __init__(self, inp: IO[bytes], out: IO[bytes]) -> None:
        self._in = inp
        self._out = out
        self._cls: type | None = None
        self.module_file: str | None = None
        self._instances: dict[int, Any] = {}
        self._next_id = 1
        self._workdir = Path(".")
        self._max_artifact = 64 * 1024 * 1024

    # ---- wire ------------------------------------------------------------

    def _send(self, message: dict[str, Any]) -> None:
        try:
            body = wire.encode(message)
        except (TypeError, ValueError) as exc:
            body = wire.encode(
                {"ok": False, "error_type": "TypeError", "message": f"cannot send result: {exc}"}
            )
        wire.write_frame(self._out, body)

    def _receive(self) -> dict[str, Any] | None:
        body = wire.read_frame(self._in, _MAX_REQUEST_BYTES)
        if body is None:
            return None
        return pickle.loads(body)  # the server is trusted; the worker is not

    def lake_call(self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        self._send({"lake": method, "args": list(args), "kwargs": kwargs})
        reply = self._receive()
        if reply is None:
            raise SystemExit(0)
        if not reply.get("ok"):
            raise PermissionError(reply.get("message") or "the data read was refused")
        return reply.get("value")

    # ---- boot ------------------------------------------------------------

    def boot(self, message: dict[str, Any]) -> dict[str, Any]:
        self._workdir = Path(message["workdir"])
        self._max_artifact = int(message["max_artifact_mb"]) * 1024 * 1024
        source = Path(message["file"]).read_text(encoding="utf-8")
        module_name = str(message["module"])
        layers = ["process", "clean_environment"]
        # Before the libraries, so it covers every thread they start.
        layers += kernel.lock_down(read_roots=_read_roots(), write_root=str(self._workdir))
        # Heavy libraries load before the limits and the audit hook, from the Python install.
        import numpy  # noqa: F401
        import pandas  # noqa: F401

        import stonks.core.interval
        import stonks.core.params
        import stonks.core.types  # noqa: F401
        from stonks.strategies.base import BaseStrategy

        os.chdir(self._workdir)
        layers += guard.apply_os_limits(
            memory_mb=int(message["memory_mb"]),
            cpu_seconds=int(message["cpu_seconds"]),
            max_file_mb=int(message["max_artifact_mb"]),
        )
        guard.install_audit_guard(
            read_roots=_read_roots(),
            write_root=str(self._workdir),
            deny_roots=[str(p) for p in message.get("deny_roots", ())],
        )
        sys.dont_write_bytecode = True
        layers.append("audit_hook")
        if message.get("network_namespace"):
            layers.append("network_namespace")

        package = sys.modules.setdefault(_USER_NAMESPACE, types.ModuleType(_USER_NAMESPACE))
        package.__path__ = []  # type: ignore[attr-defined]
        module = types.ModuleType(module_name)
        module.__file__ = self.module_file = str(message["file"])
        sys.modules[module_name] = module
        code = compile(source, module.__file__, "exec")
        exec(code, module.__dict__)
        classes = [
            obj
            for obj in vars(module).values()
            if inspect.isclass(obj)
            and issubclass(obj, BaseStrategy)
            and obj.__module__ == module_name
        ]
        if len(classes) != 1:
            names = ", ".join(c.__name__ for c in classes) or "none"
            raise ValueError(
                f"a code strategy must define exactly one BaseStrategy subclass (found {names})"
            )
        cls = classes[0]
        self._cls = cls
        return {
            "class_name": cls.__name__,
            "parameter_spec": [dataclasses.asdict(s) for s in cls.parameter_spec()],
            "meta": {
                "id": cls.id,
                "title": cls.title,
                "summary": cls.summary,
                "hypothesis": cls.hypothesis,
                "alpha_family": cls.alpha_family,
                "premise": cls.premise,
                "label_horizon_bars": cls.label_horizon_bars,
                "required_history_bars": cls.required_history_bars,
                "data_tables": list(cls.data_tables),
                "applicable_asset_classes": list(cls.applicable_asset_classes),
                "short_capable": cls.short_capable,
                "fits": cls.fit is not BaseStrategy.fit,
            },
            "layers": layers,
        }

    # ---- calls -----------------------------------------------------------

    def _state(self, iid: int) -> dict[str, Any]:
        inst = self._instances[iid]
        return {
            "iid": iid,
            "params": dict(inst.params),
            "id": inst.id,
            "applicable_asset_classes": list(inst.applicable_asset_classes),
            "supports_short": bool(inst.supports_short),
            "label_horizon_bars": int(inst.label_horizon_bars),
            "required_history_bars": int(inst.required_history_bars),
            "data_tickers": list(inst.data_tickers()),
            "traded_tickers": list(inst.traded_tickers() or ()),
        }

    def _add(self, inst: Any) -> dict[str, Any]:
        iid = self._next_id
        self._next_id += 1
        self._instances[iid] = inst
        return self._state(iid)

    def handle(self, request: dict[str, Any]) -> Any:
        op = request["op"]
        assert self._cls is not None
        if op == "new":
            return self._add(self._cls(dict(request["params"])))
        if op == "load":
            target = self._workdir / f"load_{self._next_id}"
            for rel, data in request["files"].items():
                path = (target / rel).resolve()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            return self._add(self._cls.load(target))
        inst = self._instances[int(request["iid"])]
        if op == "drop":
            self._instances.pop(int(request["iid"]), None)
            return None
        if op == "copy":
            return self._add(copy.deepcopy(inst))
        if op == "estimate_return":
            lake = _LakeHandle(self)
            return inst.estimate_return(request["ticker"], request["as_of"], lake)
        if op == "extract_features":
            features = inst.extract_features(request["ticker"], request["as_of"], _LakeHandle(self))
            return {str(k): float(v) for k, v in dict(getattr(features, "values", {})).items()}
        if op == "decide":
            orders = inst.decide(
                request["picks"], request["portfolio"], request["prices"], request["as_of"]
            )
            from stonks.core.types import Order

            if not isinstance(orders, list) or not all(isinstance(o, Order) for o in orders):
                raise TypeError("decide must return a list of Order")
            return [dataclasses.asdict(o) for o in orders]
        if op == "fit":
            inst.fit(request["dataset"])
            return self._state(int(request["iid"]))
        if op == "save":
            return self._save(inst)
        raise ValueError(f"unknown op {op!r}")

    def _save(self, inst: Any) -> dict[str, str]:
        target = self._workdir / f"save_{self._next_id}"
        self._next_id += 1
        inst.save(target)
        files: dict[str, str] = {}
        total = 0
        for path in sorted(target.rglob("*")):
            if not path.is_file():
                continue
            data = path.read_bytes()
            total += len(data)
            if total > self._max_artifact:
                raise ValueError("the saved strategy is larger than the sandbox allows")
            files[path.relative_to(target).as_posix()] = base64.b64encode(data).decode("ascii")
        return files

    def serve(self) -> None:
        while True:
            request = self._receive()
            if request is None:
                return
            try:
                result = self.handle(request)
            except BaseException as exc:
                if isinstance(exc, KeyboardInterrupt):
                    raise
                self._send(_failure(exc, self.module_file))
                continue
            self._send({"ok": True, "result": result})


class _LakeHandle:
    """The read-only data handle user code gets as ``lake``: every method
    call goes to the server, which serves only reads it allows."""

    def __init__(self, worker: _Worker) -> None:
        self.__worker = worker

    def __deepcopy__(self, memo: dict[int, Any]) -> _LakeHandle:
        return self  # a copied strategy that kept its handle reads the same lake

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        worker = self.__worker

        def call(*args: Any, **kwargs: Any) -> Any:
            return worker.lake_call(name, args, kwargs)

        return call


def _read_roots() -> list[str]:
    """The folders the worker may read: the Python install, the code on its
    path and the time zone data."""
    roots = [p for p in sys.path if p and os.path.isdir(p)]
    roots += [sys.prefix, sys.base_prefix, sys.exec_prefix]
    return roots + [p for p in _tz_paths() if os.path.isdir(p)]


def _tz_paths() -> list[str]:
    try:
        import zoneinfo

        return list(zoneinfo.TZPATH)
    except Exception:  # pragma: no cover - zoneinfo is stdlib
        return []


def main() -> None:
    inp = sys.stdin.buffer
    out = sys.stdout.buffer
    devnull = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - lives as long as the worker
    sys.stdin = devnull
    sys.stdout = devnull
    sys.stderr = devnull
    worker = _Worker(inp, out)
    # First, before any user code: the interpreter's own id, so the server
    # can stop it even behind a venv launcher.
    wire.write_frame(out, wire.encode({"pid": os.getpid()}))
    body = wire.read_frame(inp, _MAX_REQUEST_BYTES)
    if body is None:
        return
    boot = pickle.loads(body)
    netns = guard.isolate_network()  # before any library starts a thread
    boot["network_namespace"] = netns
    try:
        described = worker.boot(boot)
    except BaseException as exc:
        worker._send(_failure(exc, worker.module_file))
        return
    worker._send({"ok": True, "result": described})
    worker.serve()


if __name__ == "__main__":
    main()
