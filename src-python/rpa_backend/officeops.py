"""办公文档自动化：PDF 提取/合并/拆分 + Word 读取/生成/转 PDF。

与 Electron 版 electron/office-manager.ts 同语义、同返回字段：
- pdf.extractText → {text, pages}
- pdf.merge → {success, pages, path}
- pdf.split → {success, files}
- word.extractText → {content}
- word.create → {success, path}
- word.toPdf → {success, path}（本机 Microsoft Word COM；需要安装 Word）

依赖：pypdf（纯 Python）做 PDF；python-docx 做 Word 读写；Word→PDF 走 PowerShell COM（同旧版脚本）。
"""
from __future__ import annotations

import html as _html
import os
import re
import shutil
import subprocess
import time

from .sysops import _ps_exe

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class OfficeError(Exception):
    def __init__(self, code: str, message: str, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _split_paths(raw) -> list[str]:
    if isinstance(raw, (list, tuple)):
        return [str(x).strip().strip('"') for x in raw if str(x).strip()]
    return [s.strip().strip('"') for s in re.split(r"[;\n\r]+", str(raw or "")) if s.strip()]


# ==================== PDF ====================
def _pdf_reader(file_path: str):
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("driver_missing", f"PDF 驱动 pypdf 未安装：{exc}")
    path = str(file_path or "").strip().strip('"')
    if not path:
        raise OfficeError("invalid_args", "缺少 PDF 文件路径")
    if not os.path.isfile(path):
        raise OfficeError("file_not_found", f"PDF 文件不存在：{path}")
    try:
        reader = PdfReader(path)
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:
                pass
        return reader
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("pdf_read_failed", f"读取 PDF 失败（{path}）：{exc}")


def pdf_extract_text(file_path: str = "") -> dict:
    reader = _pdf_reader(file_path)
    parts: list[str] = []
    try:
        for page in reader.pages:
            try:
                t = page.extract_text() or ""
            except Exception:
                t = ""
            parts.append(str(t).strip())
        return {"text": "\n".join(parts).strip(), "pages": len(reader.pages)}
    except OfficeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("pdf_extract_failed", f"提取 PDF 文本失败：{exc}")


def pdf_merge(paths=None, out_path: str = "") -> dict:
    try:
        from pypdf import PdfWriter  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("driver_missing", f"PDF 驱动 pypdf 未安装：{exc}")
    items = _split_paths(paths)
    if len(items) < 2:
        raise OfficeError("invalid_args", f"合并至少需要 2 个 PDF 文件（当前 {len(items)} 个）")
    out = str(out_path or "").strip().strip('"')
    if not out:
        raise OfficeError("invalid_args", "缺少输出路径")
    try:
        writer = PdfWriter()
        for p in items:
            reader = _pdf_reader(p)
            for page in reader.pages:
                writer.add_page(page)
        parent = os.path.dirname(os.path.abspath(out))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(out, "wb") as fh:
            writer.write(fh)
        return {"success": True, "pages": len(writer.pages), "path": out}
    except OfficeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("pdf_merge_failed", f"合并 PDF 失败：{exc}")


def pdf_split(file_path: str = "", out_dir: str = "", mode: str = "each", range_text: str = "") -> dict:
    try:
        from pypdf import PdfWriter  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("driver_missing", f"PDF 驱动 pypdf 未安装：{exc}")
    reader = _pdf_reader(file_path)
    src = str(file_path or "").strip().strip('"')
    total = len(reader.pages)
    base = os.path.splitext(os.path.basename(src))[0]
    out_folder = str(out_dir or "").strip().strip('"') or os.path.dirname(os.path.abspath(src))
    try:
        os.makedirs(out_folder, exist_ok=True)
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("pdf_split_failed", f"无法创建输出目录：{out_folder}（{exc}）")
    files: list[str] = []
    m = str(mode or "each") == "range"
    try:
        if m:
            mm = re.match(r"^(\d+)\s*-\s*(\d+)$", str(range_text or "").strip())
            if not mm:
                raise OfficeError("invalid_args", f"页码范围格式应为「2-4」（当前 PDF 共 {total} 页）")
            start = max(1, int(mm.group(1)))
            end = min(total, int(mm.group(2)))
            if start > end:
                raise OfficeError("invalid_args", f"页码范围无效：{start}-{end}")
            writer = PdfWriter()
            for i in range(start - 1, end):
                writer.add_page(reader.pages[i])
            out_path = os.path.join(out_folder, f"{base}_p{start}-{end}.pdf")
            with open(out_path, "wb") as fh:
                writer.write(fh)
            files.append(out_path)
        else:
            for i in range(total):
                writer = PdfWriter()
                writer.add_page(reader.pages[i])
                out_path = os.path.join(out_folder, f"{base}_第{i + 1}页.pdf")
                with open(out_path, "wb") as fh:
                    writer.write(fh)
                files.append(out_path)
        return {"success": True, "files": files}
    except OfficeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("pdf_split_failed", f"拆分 PDF 失败：{exc}")


# ==================== Word ====================
def _docx_blocks(doc):
    """按文档顺序产出段落/表格（python-docx 的 body 子元素）。"""
    from docx.oxml.ns import qn  # type: ignore
    from docx.table import Table  # type: ignore
    from docx.text.paragraph import Paragraph  # type: ignore

    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, doc)
        elif child.tag == qn("w:tbl"):
            yield Table(child, doc)


def _para_html(para) -> str:
    inner = ""
    for run in para.runs:
        text = _html.escape(run.text or "")
        if not text:
            continue
        if run.bold:
            text = f"<strong>{text}</strong>"
        if run.italic:
            text = f"<em>{text}</em>"
        inner += text
    if not inner:
        inner = _html.escape(para.text or "")
    try:
        style = (para.style.name or "").lower() if para.style is not None else ""
    except Exception:
        style = ""
    if style == "title":
        return f"<h1>{inner}</h1>"
    m = re.match(r"heading (\d+)", style)
    if m:
        level = min(6, max(1, int(m.group(1))))
        return f"<h{level}>{inner}</h{level}>"
    if style.startswith("list bullet"):
        return f"<li>{inner}</li>"
    if style.startswith("list number"):
        return f"<li>{inner}</li>"
    return f"<p>{inner}</p>"


def word_extract_text(file_path: str = "", fmt: str = "text") -> dict:
    try:
        from docx import Document  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("driver_missing", f"Word 驱动 python-docx 未安装：{exc}")
    path = str(file_path or "").strip().strip('"')
    if not path:
        raise OfficeError("invalid_args", "缺少 Word 文件路径")
    if not path.lower().endswith(".docx"):
        raise OfficeError("invalid_args", "只支持 .docx（旧版 .doc 请先用 Word 另存为 .docx）")
    if not os.path.isfile(path):
        raise OfficeError("file_not_found", f"Word 文件不存在：{path}")
    try:
        doc = Document(path)
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("word_read_failed", f"读取 Word 失败（{path}）：{exc}")
    want_html = str(fmt or "text").lower() == "html"
    try:
        if not want_html:
            lines: list[str] = []
            for block in _docx_blocks(doc):
                if hasattr(block, "rows"):
                    for row in block.rows:
                        lines.append("\t".join((cell.text or "").replace("\n", " ").strip() for cell in row.cells))
                else:
                    lines.append(block.text or "")
            return {"content": "\n".join(lines).strip()}
        out: list[str] = []
        in_list = False
        for block in _docx_blocks(doc):
            if hasattr(block, "rows"):
                if in_list:
                    out.append("</ul>")
                    in_list = False
                rows_html = []
                for row in block.rows:
                    cells = "".join(f"<td>{_html.escape((c.text or '').strip())}</td>" for c in row.cells)
                    rows_html.append(f"<tr>{cells}</tr>")
                out.append("<table>" + "".join(rows_html) + "</table>")
                continue
            is_li = _para_html(block).startswith("<li>")
            if is_li and not in_list:
                out.append("<ul>")
                in_list = True
            elif not is_li and in_list:
                out.append("</ul>")
                in_list = False
            out.append(_para_html(block))
        if in_list:
            out.append("</ul>")
        return {"content": "\n".join(out)}
    except OfficeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("word_read_failed", f"读取 Word 内容失败：{exc}")


def word_create(file_path: str = "", content: str = "", title: str = "") -> dict:
    try:
        from docx import Document  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("driver_missing", f"Word 驱动 python-docx 未安装：{exc}")
    path = str(file_path or "").strip().strip('"')
    if not path:
        raise OfficeError("invalid_args", "缺少输出路径")
    if not path.lower().endswith(".docx"):
        raise OfficeError("invalid_args", "输出文件需要是 .docx")
    try:
        doc = Document()
        if str(title or "").strip():
            doc.add_heading(str(title).strip(), level=0)
        added = False
        for raw in str(content or "").splitlines():
            line = raw.rstrip()
            if not line.strip():
                continue
            added = True
            if line.startswith("## "):
                doc.add_heading(line[3:].strip(), level=2)
            elif line.startswith("# "):
                doc.add_heading(line[2:].strip(), level=1)
            elif line.startswith("- "):
                doc.add_paragraph(line[2:].strip(), style="List Bullet")
            else:
                doc.add_paragraph(line)
        if not added and not str(title or "").strip():
            doc.add_paragraph("")
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        doc.save(path)
        return {"success": True, "path": path}
    except OfficeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("word_create_failed", f"生成 Word 失败：{exc}")


def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _word_to_pdf_script(src: str, out: str) -> str:
    return "\r\n".join([
        '$ErrorActionPreference = "Stop"',
        "$word = New-Object -ComObject Word.Application",
        "$word.Visible = $false",
        "try {",
        f"  $doc = $word.Documents.Open({_ps_quote(src)}, $false, $true)",
        f"  $doc.SaveAs2({_ps_quote(out)}, 17)",
        "  $doc.Close($false)",
        "} finally {",
        "  $word.Quit()",
        "}",
        'Write-Output "OK"',
    ])


def word_to_pdf(file_path: str = "", out_path: str = "") -> dict:
    path = str(file_path or "").strip().strip('"')
    if not path:
        raise OfficeError("invalid_args", "缺少 Word 文件路径")
    if not re.search(r"\.docx?$", path, re.I):
        raise OfficeError("invalid_args", "只支持 .doc / .docx")
    if not os.path.isfile(path):
        raise OfficeError("file_not_found", f"Word 文件不存在：{path}")
    src = os.path.abspath(path)
    out = str(out_path or "").strip().strip('"')
    out = os.path.abspath(out) if out else os.path.join(os.path.dirname(src), os.path.splitext(os.path.basename(src))[0] + ".pdf")
    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)
    try:
        out_before = os.path.getmtime(out)
    except Exception:
        out_before = -1.0
    from .platform_utils import IS_MACOS, IS_WINDOWS, subprocess_win_kwargs, unsupported_platform_message
    if not IS_WINDOWS:
        return _non_win_word_to_pdf(src, out, parent, is_macos=IS_MACOS)
    script = _word_to_pdf_script(src, out)
    ps = _ps_exe()
    try:
        proc = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=60,
            **subprocess_win_kwargs(),
        )
    except subprocess.TimeoutExpired:
        raise OfficeError("word_to_pdf_failed", "Word 转 PDF 超时（60s）：文档可能太大或 Word 弹了对话框")
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("word_to_pdf_failed", f"Word 转 PDF 失败：{exc}")

    stderr = (proc.stderr or b"").decode("gb18030", "replace") if isinstance(proc.stderr, bytes) else str(proc.stderr or "")
    stdout = (proc.stdout or b"").decode("gb18030", "replace") if isinstance(proc.stdout, bytes) else str(proc.stdout or "")
    raw = (stderr or stdout or "").strip()

    def generated() -> bool:
        try:
            return os.path.isfile(out) and (out_before < 0 or os.path.getmtime(out) > out_before)
        except Exception:
            return False

    if proc.returncode != 0:
        # Word COM 常见怪癖：SaveAs2 成功但 Quit 报 RPC 断开（0x800706BE）→ 只要 PDF 是这次生成的就算成功
        if generated():
            return {"success": True, "path": out}
        first = raw.splitlines()[0] if raw else f"PowerShell 退出码 {proc.returncode}"
        if re.search(r"800A01AD|80040154|检索 COM 类工厂|没有注册类|ActiveX|Word\.Application", first, re.I):
            raise OfficeError("word_missing", f"Word 转 PDF 失败：需要本机安装 Microsoft Word（{first}）")
        raise OfficeError("word_to_pdf_failed", f"Word 转 PDF 失败：{first}")
    if not os.path.isfile(out):
        raise OfficeError("word_to_pdf_failed", "Word 转 PDF 结束但没找到输出文件（可能被 Word 拒绝转换）")
    return {"success": True, "path": out}


# ==================== macOS / 跨平台 Word 扩展 ====================
def word_append(file_path: str = "", content: str = "") -> dict:
    """向已有 .docx 追加段落（纯 python-docx，全平台可用）。"""
    try:
        from docx import Document  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("driver_missing", f"Word 驱动 python-docx 未安装：{exc}")
    path = str(file_path or "").strip().strip('"')
    if not path or not os.path.isfile(path):
        raise OfficeError("file_not_found", f"Word 文件不存在：{path}")
    doc = Document(path)
    added = 0
    for raw in str(content or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        doc.add_paragraph(line)
        added += 1
    doc.save(path)
    return {"success": True, "path": path, "addedParagraphs": added}


def word_replace(file_path: str = "", old_text: str = "", new_text: str = "", out_path: str = "") -> dict:
    """在 .docx 的段落和表格单元格中批量替换文本（纯 python-docx，全平台可用）。"""
    try:
        from docx import Document  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("driver_missing", f"Word 驱动 python-docx 未安装：{exc}")
    path = str(file_path or "").strip().strip('"')
    if not path or not os.path.isfile(path):
        raise OfficeError("file_not_found", f"Word 文件不存在：{path}")
    target_old = str(old_text or "")
    target_new = str(new_text or "")
    if not target_old:
        raise OfficeError("invalid_args", "缺少要替换的源文本")
    doc = Document(path)
    count = 0
    for p in doc.paragraphs:
        if target_old in p.text:
            count += p.text.count(target_old)
            p.text = p.text.replace(target_old, target_new)
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                if target_old in cell.text:
                    count += cell.text.count(target_old)
                    cell.text = cell.text.replace(target_old, target_new)
    save_to = str(out_path or "").strip().strip('"') or path
    parent = os.path.dirname(os.path.abspath(save_to))
    if parent:
        os.makedirs(parent, exist_ok=True)
    doc.save(save_to)
    return {"success": True, "path": save_to, "replacements": count}


def word_read_tables(file_path: str = "") -> dict:
    """提取 .docx 中所有表格的二维文本数组（纯 python-docx，全平台可用）。"""
    try:
        from docx import Document  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("driver_missing", f"Word 驱动 python-docx 未安装：{exc}")
    path = str(file_path or "").strip().strip('"')
    if not path or not os.path.isfile(path):
        raise OfficeError("file_not_found", f"Word 文件不存在：{path}")
    doc = Document(path)
    tables = []
    for tbl in doc.tables:
        rows = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
        tables.append(rows)
    return {"success": True, "tables": tables, "count": len(tables)}


def word_convert(file_path: str = "", target_format: str = "txt", out_path: str = "") -> dict:
    """使用 macOS 原生 textutil 将 .doc/.docx 转换为 txt / html / rtf。"""
    from .platform_utils import IS_MACOS
    path = str(file_path or "").strip().strip('"')
    if not path or not os.path.isfile(path):
        raise OfficeError("file_not_found", f"Word 文件不存在：{path}")
    fmt = str(target_format or "txt").lower().lstrip(".")
    if fmt not in ("txt", "html", "rtf"):
        raise OfficeError("invalid_args", f"不支持的转换格式：{fmt}（可选 txt / html / rtf）")
    src = os.path.abspath(path)
    out = str(out_path or "").strip().strip('"')
    out = os.path.abspath(out) if out else os.path.splitext(src)[0] + f".{fmt}"
    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)
    textutil = shutil.which("textutil") or ("/usr/bin/textutil" if os.path.isfile("/usr/bin/textutil") else None)
    if IS_MACOS and textutil:
        proc = subprocess.run([textutil, "-convert", fmt, "-output", out, src], capture_output=True, timeout=30)
        if proc.returncode == 0 and os.path.isfile(out):
            return {"success": True, "path": out, "format": fmt, "method": "textutil"}
        raise OfficeError("word_convert_failed", f"textutil 转换失败：{proc.stderr.decode('utf-8', 'replace')}")
    raise OfficeError("unsupported_platform", f"当前系统未提供 {fmt} 转换工具")


def _mac_render_text_to_pdf(text: str, out_pdf: str) -> None:
    """使用 macOS 原生 Quartz + CoreText 将文档正文渲染为多页 A4 PDF（无外部依赖）。"""
    import CoreText  # type: ignore
    import Foundation  # type: ignore
    import Quartz  # type: ignore

    url = Foundation.NSURL.fileURLWithPath_(out_pdf)
    media_box = Quartz.CGRectMake(0.0, 0.0, 595.0, 842.0)  # A4
    ctx = Quartz.CGPDFContextCreateWithURL(url, media_box, None)
    if ctx is None:
        raise OfficeError("word_to_pdf_failed", f"无法创建 PDF 上下文：{out_pdf}")
    body = text if text.strip() else " "
    attr_str = Foundation.NSAttributedString.alloc().initWithString_(body)
    framesetter = CoreText.CTFramesetterCreateWithAttributedString(attr_str)
    margin = 54.0
    idx = 0
    total_len = len(body)
    try:
        while idx < total_len:
            Quartz.CGPDFContextBeginPage(ctx, None)
            rect_path = Quartz.CGPathCreateWithRect(
                Quartz.CGRectMake(margin, margin, 595.0 - 2 * margin, 842.0 - 2 * margin),
                None,
            )
            frame = CoreText.CTFramesetterCreateFrame(framesetter, Foundation.CFRange(idx, 0), rect_path, None)
            CoreText.CTFrameDraw(frame, ctx)
            vis = CoreText.CTFrameGetVisibleStringRange(frame)
            Quartz.CGPDFContextEndPage(ctx)
            if vis.length <= 0:
                break
            idx += vis.length
    finally:
        Quartz.CGPDFContextClose(ctx)


def _mac_word_to_pdf(src: str, out: str) -> dict:
    """macOS 原生 Word 转 PDF：优先 Microsoft Word AppleScript，回退 textutil + Quartz/CoreText。"""
    from .platform_utils import escape_applescript_string, run_osascript

    if os.path.isdir("/Applications/Microsoft Word.app"):
        s_esc = escape_applescript_string(src)
        o_esc = escape_applescript_string(out)
        script = "\n".join([
            'tell application "Microsoft Word"',
            f'  open POSIX file "{s_esc}"',
            f'  save as active document file name "{o_esc}" file format format PDF',
            '  close active document saving no',
            'end tell',
        ])
        rc, _, _ = run_osascript(script, timeout=45)
        if rc == 0 and os.path.isfile(out) and os.path.getsize(out) > 0:
            return {"success": True, "path": out, "method": "microsoft_word_applescript"}

    text = ""
    textutil = shutil.which("textutil") or ("/usr/bin/textutil" if os.path.isfile("/usr/bin/textutil") else None)
    if textutil:
        proc = subprocess.run([textutil, "-convert", "txt", "-stdout", src], capture_output=True, timeout=30)
        if proc.returncode == 0:
            text = proc.stdout.decode("utf-8", errors="replace")
    if not text.strip() and src.lower().endswith(".docx"):
        try:
            text = word_extract_text(src, "text").get("content", "")
        except OfficeError as exc:
            raise OfficeError("word_to_pdf_failed", f"读取 Word 失败，无法转 PDF：{exc.message}")
    try:
        _mac_render_text_to_pdf(text, out)
        if os.path.isfile(out) and os.path.getsize(out) > 0:
            return {"success": True, "path": out, "method": "macos_quartz_coretext"}
    except OfficeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OfficeError("word_to_pdf_failed", f"macOS 原生 PDF 渲染失败：{exc}")
    raise OfficeError("word_to_pdf_failed", "未能生成 PDF 文件")


def _non_win_word_to_pdf(src: str, out: str, parent: str, is_macos: bool) -> dict:
    from .platform_utils import unsupported_platform_message

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice and os.path.isfile("/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        soffice = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    if soffice:
        try:
            proc = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", parent or os.path.dirname(src), src],
                capture_output=True,
                timeout=60,
            )
            generated_pdf = os.path.join(parent or os.path.dirname(src), os.path.splitext(os.path.basename(src))[0] + ".pdf")
            if proc.returncode == 0 and os.path.isfile(generated_pdf):
                if os.path.abspath(generated_pdf) != os.path.abspath(out):
                    shutil.move(generated_pdf, out)
                return {"success": True, "path": out, "method": "libreoffice"}
        except Exception as exc:  # noqa: BLE001
            raise OfficeError("word_to_pdf_failed", f"LibreOffice Word 转 PDF 失败：{exc}")
    if is_macos:
        return _mac_word_to_pdf(src, out)
    raise OfficeError("unsupported_platform", unsupported_platform_message("Word 转 PDF（可安装 LibreOffice 自动支持）"))
