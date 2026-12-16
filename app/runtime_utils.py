"""轻量级运行时网络与 MIME 辅助工具（不依赖 Streamlit，避免启动阶段触发缓存上下文警告）。"""
import mimetypes
import socket


def register_static_mimetypes():
    """注册 Windows 下可能缺失的静态资源 MIME 类型，避免字体/JS 被当成 text/plain。"""
    for mime_type, ext in (
        ("font/woff2", ".woff2"),
        ("font/woff", ".woff"),
        ("application/javascript", ".js"),
        ("application/javascript", ".mjs"),
        ("text/css", ".css"),
    ):
        mimetypes.add_type(mime_type, ext, strict=True)


def get_dual_stack_server_address() -> str:
    """探测系统是否支持 IPv6+IPv4 双栈监听（'::'），解决 Windows 下 localhost 走 ::1 超时问题。"""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        sock.bind(("::", 0))
        return "::"
    except OSError:
        return "0.0.0.0"
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
