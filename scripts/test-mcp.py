import asyncio
import os
import json

from pathlib import Path
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env")

MCP_URL = os.getenv(
    "RADAR_MCP_URL",
    "http://127.0.0.1:9280/mcp-readonly"
)


async def main():

    print("Connecting to Radar MCP:", MCP_URL)

    async with streamablehttp_client(MCP_URL) as (
        read_stream,
        write_stream,
        _
    ):

        async with ClientSession(
            read_stream,
            write_stream
        ) as session:

            await session.initialize()

            print("MCP session initialized successfully.")

            result = await session.list_tools()

            catalog = []

            for tool in result.tools:

                catalog.append(
                    tool.model_dump(
                        mode="json",
                        exclude_none=True
                    )
                )

                print("\n" + "=" * 60)
                print("Tool:", tool.name)
                print("Description:", tool.description)

                print("Input schema:")
                print(json.dumps(
                    tool.inputSchema,
                    indent=2
                ))

            output = ROOT / "config" / "mcp-tools.json"

            output.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            output.write_text(
                json.dumps(catalog, indent=2)
            )

            print("\nTotal tools:", len(catalog))
            print("Catalog saved to:", output)
            print("Radar MCP connectivity test PASSED.")


if __name__ == "__main__":
    asyncio.run(main())
