"""Read-only Prometheus exporter for persistent Strata conversation checkpoints."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path("/data/Strata-data/conversation-spill")
CAPACITY_BYTES = 16 * 1024**3


def snapshot() -> tuple[int, int]:
    sessions = []
    metadata = []
    if ROOT.is_dir():
        for path in ROOT.rglob("conv-*"):
            if path.is_symlink() or not path.is_file():
                continue
            if path.name.endswith(".session"):
                sessions.append(path)
            elif path.name.endswith(".meta"):
                metadata.append(path)
    bytes_used = sum(p.stat(follow_symlinks=False).st_size for p in sessions + metadata)
    return len(sessions), bytes_used


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/metrics":
            self.send_error(404)
            return
        files, used = snapshot()
        body = (
            "# HELP strata_spill_checkpoint_files Persistent conversation checkpoint files.\n"
            "# TYPE strata_spill_checkpoint_files gauge\n"
            f"strata_spill_checkpoint_files {files}\n"
            "# HELP strata_spill_checkpoint_bytes Session and metadata bytes used by persistent checkpoints.\n"
            "# TYPE strata_spill_checkpoint_bytes gauge\n"
            f"strata_spill_checkpoint_bytes {used}\n"
            "# HELP strata_spill_capacity_bytes Configured persistent checkpoint size cap.\n"
            "# TYPE strata_spill_capacity_bytes gauge\n"
            f"strata_spill_capacity_bytes {CAPACITY_BYTES}\n"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args) -> None:
        return


ThreadingHTTPServer(("0.0.0.0", 9109), Handler).serve_forever()
