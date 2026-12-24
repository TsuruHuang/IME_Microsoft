"""Fit volatile input history into a bounded prompt without discarding older topics."""
import re


def select_context(history, prefix, budget=4096):
    if not isinstance(history, str) or len(history) > 32768:
        raise ValueError('输入上下文超过 32768 字符')
    if type(budget) is not int or not 256 <= budget <= 6000:
        raise ValueError('模型上下文预算应为 256–6000 字符')
    return trim_context(history, prefix, budget)


def trim_context(history, prefix, budget):
    """Internal final-budget trim, including budgets smaller than 256 chars.

    Retrieved TSF documents put the current passage FIRST, followed by relevant
    older excerpts. Their last characters are not the current caret position.
    """
    if type(budget) is not int or budget < 0:
        raise ValueError('模型上下文字符预算无效')
    if budget == 0:
        return ''
    if len(history) <= budget:
        return history
    document_marker = '[Current document before caret]\n'
    if history.startswith(document_marker):
        current, separator, excerpts = history[len(document_marker):].partition('\n[Relevant document excerpt ')
        if budget <= len(document_marker) + 32:
            return current[-budget:]
        # Leave the caret-near passage as the dominant evidence. Excerpt markers
        # stay attached to their content rather than being relabeled as recent.
        room = budget - len(document_marker)
        current_size = min(len(current), room * 3 // 4 if separator else room)
        result = document_marker + current[-current_size:] if current_size else document_marker
        if separator and budget - len(result) > len(separator):
            result += separator + excerpts[:budget - len(result) - len(separator)]
        return result[:budget]
    if budget < 256:
        return history[-budget:]
    # Keep the current passage intact and retrieve earlier passages relevant to it.
    recent_size = budget * 3 // 4
    recent, older = history[-recent_size:], history[:-recent_size]
    terms = set(re.findall(r'[a-z]{2,}|[\u3400-\u9fff]', (recent[-512:] + ' ' + prefix).lower()))
    chunks = [(i, older[i:i+256]) for i in range(0, len(older), 256)]
    ranked = sorted(chunks, key=lambda item: (
        len(terms & set(re.findall(r'[a-z]{2,}|[\u3400-\u9fff]', item[1].lower()))), item[0]), reverse=True)
    marker = '\n[Earlier input excerpts]\n'
    divider = '\n[Recent input]\n'
    remaining = budget - recent_size - len(marker) - len(divider)
    selected = []
    for index, chunk in ranked:
        if remaining <= 1:
            break
        piece = chunk[:remaining-1]
        selected.append((index, piece))
        remaining -= len(piece) + 1
    return marker + '\n'.join(piece for _, piece in sorted(selected)) + divider + recent
