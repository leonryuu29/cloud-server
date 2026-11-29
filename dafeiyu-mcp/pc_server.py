"""Desktop MCP entry point. It only reads and writes the shared task queue."""

import os

from mcp.server.fastmcp import FastMCP

from pc_queue import REPORT_REQUEST, edit_tasks, now_berlin, read_tasks

mcp = FastMCP("dafeiyu")


@mcp.tool()
def pc_task_list() -> str:
    """列出大肥鱼（主人在 QQ 上）交给电脑的任务。先看这个，再用 pc_task_claim 领取。"""
    tasks = [t for t in read_tasks() if t["status"] != "done"]
    if not tasks:
        return "没有待办的电脑任务。"
    return "\n\n".join(f"#{t['id']} [{t['status']}] {t['title']}（{t['created']}）\n{t['detail']}" for t in tasks)


@mcp.tool()
def pc_task_claim(task_id: int, agent: str) -> str:
    """领取一个任务，表示你开始做了。agent 填你自己的名字，比如 "Claude Code" 或 "Codex"。"""
    def claim(tasks):
        for t in tasks:
            if t["id"] == task_id:
                if t["status"] != "pending":
                    return f"#{task_id} 现在是 {t['status']}，不能领取。"
                t.update(status="claimed", agent=agent[:30], claimed=now_berlin())
                return f"已领取 #{task_id}「{t['title']}」。要求：\n{t['detail']}\n做完后调用 pc_task_done 填写结果。"
        return f"没有 #{task_id}。"
    return edit_tasks(claim)


@mcp.tool()
def pc_task_done(task_id: int, result: str) -> str:
    """任务做完后调用：result 写清楚做了什么、结果是什么、文件放在哪（主人会在 QQ 上看到，写简洁）。
    调用后大肥鱼会马上在 QQ 上把结果告诉主人。"""
    def done(tasks):
        for t in tasks:
            if t["id"] == task_id:
                t.update(status="done", result=result[:3000], finished=now_berlin(), reported=False)
                return True
        return False
    if not edit_tasks(done):
        return f"没有 #{task_id}。"
    try:
        REPORT_REQUEST.touch(exist_ok=True)
    except OSError:
        return f"#{task_id} 已保存完成结果，但未能提交汇报请求。"
    return f"#{task_id} 已保存完成结果，并提交了汇报请求。"


if __name__ == "__main__":
    if os.geteuid() == 0:
        raise SystemExit("请使用专用的非 root SSH 账户运行桌面 MCP")
    mcp.run()
