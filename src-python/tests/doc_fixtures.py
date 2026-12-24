"""测试用最小 PDF 生成器（不依赖 reportlab，纯手写 PDF 语法）。"""
from __future__ import annotations


def _esc(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[str]) -> bytes:
    """生成一个含给定 ASCII 文本的最小 PDF（每页一行文本），供 pypdf 提取/合并/拆分测试。"""
    parts: list[str] = []
    n = len(pages)
    # 对象编号：1 Catalog, 2 Pages, 3 Font, 之后每页两个对象（Page, Content）
    page_nums: list[int] = []
    content_nums: list[int] = []
    num = 4
    for _ in range(n):
        page_nums.append(num)
        content_nums.append(num + 1)
        num += 2

    objs: dict[int, str] = {}
    objs[1] = "<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = "<< /Type /Pages /Kids [" + " ".join(f"{p} 0 R" for p in page_nums) + f"] /Count {n} >>"
    objs[3] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    for i, text in enumerate(pages):
        content = f"BT /F1 12 Tf 20 100 Td ({_esc(text)}) Tj ET"
        objs[page_nums[i]] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_nums[i]} 0 R >>"
        )
        objs[content_nums[i]] = f"<< /Length {len(content.encode('latin-1'))} >>\nstream\n{content}\nendstream"

    total = max(objs)
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for i in range(1, total + 1):
        offsets[i] = len(out)
        out.extend(f"{i} 0 obj\n{objs[i]}\nendobj\n".encode("latin-1"))
    xref_pos = len(out)
    out.extend(f"xref\n0 {total + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for i in range(1, total + 1):
        out.extend(f"{offsets[i]:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer\n<< /Size {total + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return bytes(out)
