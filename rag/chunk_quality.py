"""检查分块能否覆盖清洗后的原文，并汇总章节、短块和编号异常。"""

from collections import Counter, defaultdict


def check_span(source, chunks, limit, location):
    """按出现顺序核对原文。允许首尾空白和重叠，禁止丢字、改字或越界。"""
    text = "".join(source.split())
    cursor = 0
    for chunk in chunks:
        part = "".join(chunk.page_content.split())
        if not part or len(chunk.page_content) > limit:
            raise ValueError(f"{location} 存在空文本或超长块")
        # 找到能接续上一块的最靠后位置，兼容重复文字及重叠区。
        start = text.rfind(part, max(0, cursor - len(part)), cursor + len(part))
        if start < 0 or start > cursor:
            raise ValueError(f"{location} 分块与原文不符，位置 {cursor}")
        cursor = start + len(part)
    if cursor != len(text):
        raise ValueError(f"{location} 分块未覆盖全部原文")


def quality_report(chunks):
    """统计按书分开。编号跳跃、重复及短块仅列入复核，不自动改写 OCR。"""
    books = defaultdict(list)
    for doc in chunks:
        books[doc.metadata["book_id"]].append(doc)
    result = {}
    for book, docs in books.items():
        lengths = [len(d.page_content) for d in docs]
        labels = {key: set() for key in ("chapter", "section", "subsection")}
        last_number = {}
        warnings = []
        for doc in docs:
            m = doc.metadata
            for key, seen in labels.items():
                label = m[key]
                if not label or label in seen:
                    continue
                seen.add(label)
                if key == "chapter":
                    continue
                number = label.split()[0]
                parent, n = number.rsplit(".", 1)
                previous = last_number.get(parent, 0)
                if int(n) != previous + 1 or " " not in label:
                    warnings.append(dict(pdf_page=m["pdf_page"], heading=label,
                                         expected=f"{parent}.{previous + 1}"))
                last_number[parent] = int(n)

        result[book] = {
            "pages": len({d.metadata["pdf_page"] for d in docs}),
            "chunks": len(docs),
            "types": dict(Counter(d.metadata["content_type"] for d in docs)),
            "distinct_headings": {key: len(values) for key, values in labels.items()},
            "min_length": min(lengths), "max_length": max(lengths),
            "mean_length": round(sum(lengths) / len(lengths), 1),
            "shorter_than_50": sum(n < 50 for n in lengths),
            "short_body_chunks": [d.metadata["chunk_id"] for d in docs
                                  if len(d.page_content) < 50 and d.metadata["content_type"] == "body"],
            "numbering_warnings": warnings,
        }
    return {"total_chunks": len(chunks), "books": result}
