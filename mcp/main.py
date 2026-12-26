"""Production entry point for the stdlib MCP service."""
import os

from .server import DockerPostuladorExecutor, MCPApplication, PsqlStore, serve


def main() -> None:
    store = PsqlStore()
    app = MCPApplication(store, DockerPostuladorExecutor())
    serve("127.0.0.1", int(os.environ.get("LC_MCP_PORT", "8765")), app)


if __name__ == "__main__":
    main()
