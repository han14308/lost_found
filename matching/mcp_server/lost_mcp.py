"""습득물 공고 MCP 서버. 공고 읽기는 Resource, 공고 게시는 Tool."""
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError

from app import storage
from mcp_server.client import MCP_HOST, MCP_PORT

mcp = MCPServer("lost_found")


@mcp.resource("lost://notices/{notice_id}", mime_type="application/json")
def notice_info(notice_id: str) -> dict:
    notice = storage.get_public_notice(notice_id)
    if notice is None:
        raise ResourceError(f"{notice_id} 공고를 찾을 수 없습니다.")
    return notice


@mcp.tool()
def publish_notice(notice: dict, verify_features: dict, thread_id: str) -> dict:
    """담당자가 승인한 습득물 공고와 수령 시 본인확인 정보를 저장한다."""
    notice_id = storage.publish_notice(notice, verify_features, thread_id)
    return {"notice_id": notice_id, "count": storage.count_notices()}


if __name__ == "__main__":
    storage.migrate()
    mcp.run("streamable-http", host=MCP_HOST, port=MCP_PORT)
