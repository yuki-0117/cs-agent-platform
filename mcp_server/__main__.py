import argparse

from mcp_server.server import CSMCPServer, create_http_app, serve_stdio

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="CloudHome Orders MCP server")
    ap.add_argument("--stdio", action="store_true")
    ap.add_argument("--http", action="store_true")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8100)
    args = ap.parse_args()
    server = CSMCPServer()
    if args.http:
        import uvicorn

        uvicorn.run(create_http_app(server), host=args.host, port=args.port)
    else:
        serve_stdio(server)
