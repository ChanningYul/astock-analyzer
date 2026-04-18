"""飞书机器人推送模块

通过飞书自定义机器人 Webhook 发送消息通知，
支持文本、Markdown 以及每日异动报告三种消息格式。
无 Webhook 时优雅降级为终端打印。
"""
import json
import logging
import os
from datetime import datetime
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)


class FeishuPusher:
    """飞书自定义机器人消息推送

    使用方式::

        pusher = FeishuPusher()                       # 从环境变量读取 webhook
        pusher = FeishuPusher(webhook_url="https://")  # 直接传入 webhook

        pusher.send_text("Hello")
        pusher.send_markdown("**Bold** text")
        pusher.send_daily_report("日报", "内容", ["000001"])
    """

    # 飞书 Webhook 消息类型常量
    MSG_TYPE_TEXT = "text"
    MSG_TYPE_MARKDOWN = "interactive"  # 飞书卡片用 interactive

    def __init__(
        self,
        webhook_url: Optional[str] = None,
        timeout: int = 10,
    ) -> None:
        """初始化推送器

        Args:
            webhook_url: 飞书自定义机器人 Webhook 地址。
                         若为 None 则从环境变量 ``FEISHU_WEBHOOK_URL`` 读取。
            timeout:     HTTP 请求超时秒数。
        """
        self.webhook_url: Optional[str] = webhook_url or os.getenv("FEISHU_WEBHOOK_URL")
        self.timeout: int = timeout

        if self.webhook_url:
            logger.info("已配置 Webhook，将推送消息到飞书")
        else:
            logger.info("未配置 Webhook，消息将打印到终端（降级模式）")

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _post(self, payload: dict[str, Any]) -> bool:
        """发送 HTTP POST 到飞书 Webhook

        Args:
            payload: 完整的消息体（JSON-serializable）。

        Returns:
            True 表示发送成功，False 表示失败或处于降级模式。
        """
        # 降级模式：打印到终端
        if not self.webhook_url:
            self._print_to_terminal(payload)
            return False

        try:
            resp = requests.post(
                self.webhook_url,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            result = resp.json()

            # 飞书返回 {"code": 0} 表示成功
            if result.get("code") == 0:
                logger.info("消息发送成功")
                return True
            else:
                logger.warning("发送失败: %s", result.get('msg', result))
                return False

        except requests.exceptions.Timeout:
            logger.warning("发送超时")
            return False
        except requests.exceptions.RequestException as e:
            logger.warning("发送异常: %s", e)
            return False

    @staticmethod
    def _print_to_terminal(payload: dict[str, Any]) -> None:
        """将消息体以可读格式打印到终端（降级模式）"""
        msg_type = payload.get("msg_type", "unknown")

        if msg_type == "text":
            content = payload.get("content", {}).get("text", "")
            print(f"\n{'='*50}")
            print(f"[终端输出 · 文本消息]")
            print(f"{'='*50}")
            print(content)
            print(f"{'='*50}\n")

        elif msg_type == "interactive":
            # 卡片消息
            card = payload.get("card", {})
            header = card.get("header", {})
            title_obj = header.get("title", {})
            title = title_obj.get("content", title_obj.get("text", ""))
            print(f"\n{'='*50}")
            print(f"[终端输出 · 卡片消息] {title}")
            print(f"{'='*50}")
            for element in card.get("elements", []):
                tag = element.get("tag", "")
                if tag == "markdown":
                    print(element.get("content", ""))
                elif tag == "div":
                    text_obj = element.get("text", {})
                    print(text_obj.get("content", text_obj.get("text", "")))
            print(f"{'='*50}\n")
        else:
            # 兜底：直接打印 JSON
            print(f"\n{'='*50}")
            print(f"[终端输出]")
            print(f"{'='*50}")
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            print(f"{'='*50}\n")

    # ------------------------------------------------------------------
    # 公开接口
    # ------------------------------------------------------------------

    def send_text(self, message: str) -> bool:
        """发送纯文本消息

        Args:
            message: 文本内容。

        Returns:
            是否成功送达（降级模式返回 False）。
        """
        payload = {
            "msg_type": self.MSG_TYPE_TEXT,
            "content": {
                "text": message,
            },
        }
        return self._post(payload)

    def send_markdown(self, message: str, title: str = "通知") -> bool:
        """发送 Markdown 卡片消息

        Args:
            message: Markdown 格式的消息内容。
            title:   卡片标题。

        Returns:
            是否成功送达。
        """
        payload = {
            "msg_type": self.MSG_TYPE_MARKDOWN,
            "card": {
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": title,
                    },
                    "template": "blue",
                },
                "elements": [
                    {
                        "tag": "markdown",
                        "content": message,
                    }
                ],
            },
        }
        return self._post(payload)

    def send_daily_report(
        self,
        title: str,
        content: str,
        stock_list: Optional[list[dict[str, Any]]] = None,
    ) -> bool:
        """发送每日异动报告

        将异动报告格式化为飞书卡片，包含标题、正文和异动股票列表。

        Args:
            title:      报告标题，如 ``"A股异动日报 2026-04-16"``。
            content:    报告正文（Markdown 格式）。
            stock_list: 异动股票列表，每项为 dict，建议包含
                        ``code`` / ``name`` / ``pct_change`` 字段。

        Returns:
            是否成功送达。
        """
        elements: list[dict[str, Any]] = []

        # 正文内容
        elements.append({
            "tag": "markdown",
            "content": content,
        })

        # 异动股票表格
        if stock_list:
            # 构建表格 Markdown
            table_lines = [
                "| 序号 | 代码 | 名称 | 涨跌幅 |",
                "|:----:|:----:|:----:|:------:|",
            ]
            for i, stock in enumerate(stock_list, 1):
                code = stock.get("code", "-")
                name = stock.get("name", "-")
                pct = stock.get("pct_change", "-")
                # 涨跌幅着色：涨红跌绿
                pct_str = f"{pct}%" if isinstance(pct, (int, float)) else str(pct)
                table_lines.append(f"| {i} | {code} | {name} | {pct_str} |")

            elements.append({"tag": "hr"})
            elements.append({
                "tag": "markdown",
                "content": "**异动股票清单：**\n\n" + "\n".join(table_lines),
            })

        # 底部时间戳
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        elements.append({"tag": "hr"})
        elements.append({
            "tag": "note",
            "elements": [
                {
                    "tag": "plain_text",
                    "content": f"生成时间: {now_str}",
                }
            ],
        })

        payload = {
            "msg_type": self.MSG_TYPE_MARKDOWN,
            "card": {
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": title,
                    },
                    "template": "turquoise",
                },
                "elements": elements,
            },
        }
        return self._post(payload)


# ---------------------------------------------------------------------------
# 自测
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    pusher = FeishuPusher()

    print("=== 测试 send_text ===")
    pusher.send_text("这是一条测试消息 🎉")

    print("\n=== 测试 send_markdown ===")
    pusher.send_markdown(
        message="**涨幅排行：**\n- 000001 平安银行 +5.2%\n- 600519 贵州茅台 +3.8%",
        title="测试 Markdown 消息",
    )

    print("\n=== 测试 send_daily_report ===")
    pusher.send_daily_report(
        title="A股异动日报 2026-04-16",
        content="今日大盘整体走强，创业板涨幅领先。\n热点板块：**AI芯片**、**新能源**。",
        stock_list=[
            {"code": "000001", "name": "平安银行", "pct_change": 5.23},
            {"code": "600519", "name": "贵州茅台", "pct_change": 3.81},
            {"code": "300750", "name": "宁德时代", "pct_change": 7.15},
        ],
    )
