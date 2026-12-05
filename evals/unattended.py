"""Standalone desktop benchmark supervisor. No chat interaction is required.

Run with the SDK venv Python; build the evaluation box first. All children have
file-backed logs, and only processes started by this supervisor are terminated.
Create <run-id>.stop in results to request cancellation and cleanup.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evals/results"
PROGRAMS = ("dentasoft", "stockpilot", "ledgerdesk", "permitvault")


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    # Windows readers and virus scanners can briefly deny replacement of an open
    # file. A status-reader race must not terminate an hours-long desktop run.
    for attempt in range(12):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 11:
                raise
            time.sleep(min(0.05 * (attempt + 1), 0.5))


def supervise(args):
    RESULTS.mkdir(parents=True, exist_ok=True)
    state_path = RESULTS / f"{args.run_id}.supervisor.json"
    if state_path.exists():
        raise RuntimeError("Run ID already has a supervisor; choose a new run ID")
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 8091)) == 0:
            raise RuntimeError("Port 8091 is occupied; refusing to interfere with another server")
    runtime = RESULTS / f"{args.run_id}-runtime"
    runtime.mkdir()
    state = {"run_id": args.run_id, "status": "starting", "pid": os.getpid(),
             "started_at": datetime.now(timezone.utc).isoformat(), "cases": [],
             "migration_seconds": 0, "max_batches": args.max_batches,
             "budget_usd": args.budget_usd, "max_hours": args.max_hours}
    children, logs = [], []
    deadline = time.monotonic() + args.max_hours * 3600

    def heartbeat():
        state["heartbeat_at"] = datetime.now(timezone.utc).isoformat()
        try:
            write_json(state_path, state)
        except PermissionError:
            print("Warning: supervisor status file is temporarily locked; evaluation continues", flush=True)
        if (RESULTS / f"{args.run_id}.stop").exists():
            raise RuntimeError("Stop file requested cancellation")
        if time.monotonic() >= deadline:
            raise TimeoutError("Supervisor wall-clock limit reached")

    def launch(command, cwd, label, env=None):
        log = (runtime / f"{label}.log").open("ab", buffering=0)
        logs.append(log)
        process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        children.append(process)
        state[f"{label}_pid"] = process.pid
        heartbeat()
        return process

    try:
        heartbeat()
        env = os.environ.copy()
        env["SONIC_EVAL_DATA_DIR"] = str(runtime)
        env["SONIC_BUDGET_USD"] = str(args.budget_usd)
        box = launch([str(Path(args.box).resolve())], ROOT / "compute-box", "box", env)
        credentials_path = runtime / "credentials.json"
        for _ in range(60):
            heartbeat()
            if box.poll() is not None:
                raise RuntimeError("Evaluation server exited; inspect box.log")
            if credentials_path.exists():
                connection = json.loads(credentials_path.read_text(encoding="utf-8"))
                try:
                    request = urllib.request.Request(connection["url"] + "/v1/machines",
                        headers={"Authorization": "Bearer " + connection["api_key"]})
                    with urllib.request.urlopen(request, timeout=2):
                        break
                except OSError:
                    pass
            time.sleep(1)
        else:
            raise TimeoutError("Server did not become ready")
        env = os.environ.copy()
        env["SONIC_AGENT_URL"] = connection["url"]
        env["SONIC_MACHINE_TOKEN"] = connection["machine_token"]
        env["SONIC_MACHINE"] = connection["machine"]
        env["SONIC_CONFIG_DIR"] = str(runtime / "agent-config")
        agent = launch([str(Path(args.agent).resolve()), "connect"], ROOT, "agent", env)
        for _ in range(60):
            heartbeat()
            if agent.poll() is not None:
                raise RuntimeError("Local agent exited; inspect agent.log")
            with urllib.request.urlopen(request, timeout=5) as response:
                machines = json.load(response)["machines"]
            if any(m["name"] == connection["machine"] and m["online"] for m in machines):
                break
            time.sleep(1)
        else:
            raise TimeoutError("Local agent did not connect")
        state["status"] = "running"
        for mode in ("batch", "migration"):
            for program in PROGRAMS:
                state["active_case"] = f"{program}/{mode}"
                runner = launch([sys.executable, "-u", str(ROOT / "evals/extraction.py"),
                    program, "--mode", mode, "--batch-size", "5", "--check-resume",
                    "--max-batches", str(args.max_batches), "--migration-seconds", "0",
                    "--credentials", str(credentials_path), "--run-id", args.run_id],
                    ROOT, f"{program}-{mode}")
                while runner.poll() is None:
                    heartbeat()
                    if box.poll() is not None or agent.poll() is not None:
                        raise RuntimeError("Server or agent exited during evaluation")
                    time.sleep(2)
                state["cases"].append({"program": program, "mode": mode, "exit_code": runner.returncode})
                heartbeat()
        report_path = RESULTS / f"{args.run_id}-extraction-report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        state["reported_cases"] = len(report["results"])
        state["completed_cases"] = sum(r["completed"] for r in report["results"])
        state["status"] = "finished" if len(report["results"]) == 8 else "finished_with_runner_errors"
        state.pop("active_case", None)
    except BaseException as error:
        state["status"] = "stopped"
        state["error"] = f"{type(error).__name__}: {error}"
    finally:
        for process in reversed(children):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        # A terminated runner might not have reached its target-app cleanup.
        from extraction import stop_target
        for program in PROGRAMS:
            try:
                stop_target(program)
            except Exception as error:
                state.setdefault("cleanup_errors", []).append(str(error))
        for log in logs:
            log.close()
        state["finished_at"] = datetime.now(timezone.utc).isoformat()
        state["children_stopped"] = all(p.poll() is not None for p in children)
        write_json(state_path, state)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--box", default="evals/results/extraction-box-unattended.exe")
    parser.add_argument("--agent", default="local-agent/target/release/SonicScrew-Local-Agent.exe")
    parser.add_argument("--budget-usd", type=float, default=50)
    parser.add_argument("--max-hours", type=float, default=24)
    parser.add_argument("--max-batches", type=int, default=1000)
    args = parser.parse_args()
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_id):
        parser.error("run ID must contain only letters, digits, underscores or hyphens")
    if args.budget_usd <= 0 or args.max_hours <= 0 or args.max_batches < 1:
        parser.error("budget, hours and batch count must be positive")
    supervise(args)
