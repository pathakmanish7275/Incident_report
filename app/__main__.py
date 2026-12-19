"""python -m app — start on loopback and print the URL."""
import os

import uvicorn

if __name__ == "__main__":
    port = int(os.getenv("RELAY_PORT", "8000"))
    print(f"Relay listening on http://127.0.0.1:{port}")
    uvicorn.run("app.server:app", host="127.0.0.1", port=port)
