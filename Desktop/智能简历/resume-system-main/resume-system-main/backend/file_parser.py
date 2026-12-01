"""
项目文件解析：把用户上传的文件转成纯文本，供 Agent 分析。

支持格式：
  - 纯文本类：.txt .md .markdown .csv .json .xml .yml .yaml .log
  - 代码类：.py .java .js .jsx .ts .tsx .vue .html .css .sql .sh .c .cpp .h .go .rs .php .rb
  - Word：.docx（用标准库 zipfile + XML 解析，不需要 python-docx）
  - PDF：.pdf（需要可选依赖 pypdf / PyPDF2，没装会给出明确提示）
  - 压缩包：.zip（只读取其中的文本/代码文件，忽略图片、二进制）

安全限制：
  - 单文件最大 8MB
  - 解析后的文本最多 20000 字（超出截断并提示）
"""

import io
import re
import zipfile
from xml.etree import ElementTree

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TEXT_CHARS = 20000

TEXT_EXTS = {
    '.txt', '.md', '.markdown', '.csv', '.json', '.xml', '.yml', '.yaml', '.log',
    '.py', '.java', '.js', '.jsx', '.ts', '.tsx', '.vue', '.html', '.htm',
    '.css', '.scss', '.sql', '.sh', '.bat', '.c', '.h', '.cpp', '.hpp', '.go',
    '.rs', '.php', '.rb', '.kt', '.swift', '.ini', '.toml', '.conf',
}
DOC_EXTS = {'.docx', '.pdf'}
ARCHIVE_EXTS = {'.zip'}
SUPPORTED_EXTS = TEXT_EXTS | DOC_EXTS | ARCHIVE_EXTS

# 单文件超过这个长度就不再往 prompt 里塞
_SINGLE_FILE_CHARS = 20000


class ParseError(ValueError):
    """可读的解析失败原因，服务器会把它转成 400 响应"""


def file_extension(filename):
    name = str(filename or '').lower()
    dot = name.rfind('.')
    return name[dot:] if dot >= 0 else ''


def parse_upload(filename, data):
    """
    返回：
        {
          "text": 纯文本,
          "meta": {"filename","ext","bytes","chars","truncated"},
          "warnings": ["..."]
        }
    解析失败抛 ParseError。
    """
    if not data:
        raise ParseError('文件是空的，请换一个文件试试')

    if len(data) > MAX_FILE_BYTES:
        raise ParseError(f'文件超过 {MAX_FILE_BYTES // 1024 // 1024}MB 限制')

    ext = file_extension(filename)
    if ext not in SUPPORTED_EXTS:
        readable = '、'.join(sorted(SUPPORTED_EXTS))
        raise ParseError(f'暂不支持 {ext or "无扩展名"} 文件，支持：{readable}')

    warnings = []
    if ext in ARCHIVE_EXTS:
        text = _read_zip(data, warnings)
    elif ext == '.docx':
        text = _read_docx(data)
    elif ext == '.pdf':
        text = _read_pdf(data)
    else:
        text = _decode_text(data)

    text = _normalize(text)
    if not text.strip():
        raise ParseError('没有从文件里提取到文字（可能是纯图片/扫描件），请换成可复制文字的版本')

    truncated = False
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
        truncated = True
        warnings.append(f'内容超过 {MAX_TEXT_CHARS} 字，已截断，建议只上传项目说明/README 这类核心文件')

    return {
        'text': text,
        'meta': {
            'filename': filename,
            'ext': ext,
            'bytes': len(data),
            'chars': len(text),
            'truncated': truncated,
        },
        'warnings': warnings,
    }


# ============================================================
# 各格式读取
# ============================================================
def _decode_text(data):
    for encoding in ('utf-8-sig', 'utf-8', 'gb18030', 'big5', 'latin-1'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode('utf-8', errors='ignore')


def _read_docx(data):
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ParseError('这个 .docx 文件损坏或其实是 .doc 格式，请另存为 .docx 后重试')

    try:
        xml = archive.read('word/document.xml')
    except KeyError:
        raise ParseError('这个 .docx 里没有正文（word/document.xml），可能不是有效的 Word 文件')

    root = ElementTree.fromstring(xml)
    namespace = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'

    lines = []
    for paragraph in root.iter(f'{namespace}p'):
        pieces = [node.text or '' for node in paragraph.iter(f'{namespace}t')]
        line = ''.join(pieces).strip()
        if line:
            lines.append(line)
    return '\n'.join(lines)


def _read_pdf(data):
    reader = None
    try:
        from pypdf import PdfReader  # 可选依赖
        reader = PdfReader(io.BytesIO(data))
    except ImportError:
        try:
            from PyPDF2 import PdfReader  # 旧版可选依赖
            reader = PdfReader(io.BytesIO(data))
        except ImportError:
            raise ParseError(
                '解析 PDF 需要额外依赖：在 backend 目录执行 '
                'pip install pypdf 后重启服务；也可以把 PDF 另存为 .docx 或 .txt 再上传'
            )

    try:
        pages = []
        for page in reader.pages:
            pages.append(page.extract_text() or '')
        return '\n'.join(pages)
    except Exception as exc:  # 损坏文件、加密文件等
        raise ParseError(f'PDF 解析失败：{str(exc)[:120]}')


def _read_zip(data, warnings):
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ParseError('压缩包损坏或不是有效的 .zip 文件')

    chunks = []
    total = 0
    used = 0
    for info in archive.infolist():
        if info.is_dir() or info.file_size > 2 * 1024 * 1024:
            continue
        name = info.filename
        if file_extension(name) not in TEXT_EXTS:
            continue
        # 跳过依赖目录/构建产物，避免全是噪声
        lowered = name.lower()
        if any(part in lowered for part in ('node_modules/', '__pycache__/', '.git/', 'dist/', 'build/')):
            continue
        try:
            content = archive.read(info)
        except Exception:
            continue
        text = _decode_text(content).strip()
        if not text:
            continue
        if len(text) > _SINGLE_FILE_CHARS:
            text = text[:_SINGLE_FILE_CHARS]
            warnings.append(f'{name} 内容过长，已截断')
        chunks.append(f'### 文件：{name}\n{text}')
        total += len(text)
        used += 1
        if total >= MAX_TEXT_CHARS or used >= 20:
            break

    if not chunks:
        raise ParseError('压缩包里没找到可分析的文本/代码文件（已忽略图片、二进制和依赖目录）')
    return '\n\n'.join(chunks)


# ============================================================
# 归一化
# ============================================================
def _normalize(text):
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', ' ', text)
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()
