"""Run CPU-bound computations in an individually stoppable process tree."""
import base64
import json
import os
from pathlib import Path
import pickle
import signal
import subprocess
import sys
import threading


class Stopped(Exception):
    pass


class Worker:
    def __init__(self):
        self.lock = threading.Lock()
        self.stopped = False
        self.process = None

    def stop(self):
        with self.lock:
            self.stopped = True
            proc = self.process
            if proc is None or proc.poll() is not None:
                return
            # PANN can itself launch a second Python interpreter for PyTorch.
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.wait(timeout=10)

    def run(self, operation, *args, progress=None, **kwargs):
        flags = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                 else {"start_new_session": True})
        with self.lock:
            if self.stopped:
                raise Stopped()
            env = {k:v for k,v in os.environ.items()
                   if k not in {"APP_ACCESS_TOKEN","OPENAI_API_KEY","OPENAI_RELAY_TOKEN","DEEPSEEK_API_KEY"}}
            self.process = proc = subprocess.Popen(
                [sys.executable, "-m", "backend.task_worker", operation],
                cwd=Path(__file__).resolve().parents[1], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, **flags)
        try:
            # Private pipe between two application processes. Only the server constructs this payload.
            with proc.stdin:
                pickle.dump((args, kwargs), proc.stdin, protocol=pickle.HIGHEST_PROTOCOL)
            for line in proc.stdout:
                kind, value = json.loads(line)
                if kind == "progress" and progress:
                    progress(value)
                elif kind == "result":
                    return value
                elif kind == "pdf":
                    return base64.b64decode(value)
                elif kind == "invalid":
                    raise ValueError(value)
                elif kind == "pwm":
                    from .pwm_reconstruction import PWMQualityError
                    raise PWMQualityError(value)
            raise RuntimeError("Computation exited without a result")
        finally:
            proc.stdout.close()
            proc.wait()
            with self.lock:
                self.process = None
                stopped = self.stopped
            if stopped:
                raise Stopped()


def main(operation):
    from .pwm_reconstruction import PWMQualityError
    from importlib import import_module

    protocol = sys.stdout
    sys.stdout = sys.stderr
    def send(kind, value):
        print(json.dumps([kind, value], allow_nan=False), file=protocol, flush=True)

    args, kwargs = pickle.load(sys.stdin.buffer)
    try:
        if operation == "identify":
            from .identification import identify
            result = identify(*args, **kwargs, progress=lambda stage: send("progress", stage))
        else:
            module, function = {
                "diagnostics": ("diagnostic_controls", "run_controls"), "replay": ("reference_replay", "replay"),
                "fault": ("fault_diagnosis", "diagnose"), "report": ("report", "build_pdf"),
                "comparison_pdf": ("comparison_report", "build_comparison_pdf")
            }[operation]
            result = getattr(import_module("." + module, __package__), function)(*args, **kwargs)
        if isinstance(result, bytes):
            send("pdf", base64.b64encode(result).decode("ascii"))
        else:
            send("result", result)
    except PWMQualityError as exc:
        send("pwm", exc.diagnostics)
    except ValueError as exc:
        send("invalid", str(exc))


if __name__ == "__main__":
    main(sys.argv[1])
