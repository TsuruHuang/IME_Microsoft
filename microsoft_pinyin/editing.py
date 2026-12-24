"""Bounded editor transitions. A changed document alone does not establish authorship."""
from dataclasses import dataclass


@dataclass(frozen=True)
class InputEvidence:
    owner: tuple
    deadline: float
    count: int
    paste: bool

    def matches(self, state, now):
        return bool(state and self.owner==(state.window,state.control) and now<=self.deadline)


def note_input(previous, state, now, key, ctrl, shift, alt):
    if not state or alt:
        return None
    paste = (ctrl and key==ord("V")) or (not ctrl and shift and key==45)
    if not paste and (ctrl or not (key==32 or 48<=key<=57 or 65<=key<=90 or 96<=key<=111
                                   or 186<=key<=192 or 219<=key<=222 or key==226)):
        return None
    count = 1
    if previous and previous.matches(state,now) and not previous.paste:
        count += previous.count
    return InputEvidence((state.window,state.control), now+.65, count, paste)


def input_matches(signal, old, new, now):
    if not signal or not signal.matches(old,now) or not signal.matches(new,now):
        return False
    if old.head_distance is None or new.head_distance is None:
        return False
    added = new.head_distance-old.head_distance+len(new.left)-len(old.left)
    return added>0 and (signal.paste or added<=signal.count)


def confirmed_edit(old,state,expected,edit):
    """Verify the total left displacement as well as the captured text and right edge."""
    if (old.right!=state.right or old.tail_distance!=state.tail_distance or
            None in (old.head_distance,state.head_distance,state.tail_distance)):
        return False
    delta=len(edit.insert)-len(edit.prefix)
    if old.head_distance+len(old.left)+delta!=state.head_distance+len(state.left):
        return False
    # Shorter replacements can reveal additional text beyond the old capture.
    return state.left==expected if old.head_distance==0 else state.left.endswith(expected)


def inserted_at_caret(old, new, native_ended=False, *, observed=False):
    if (not old or not new or (old.window, old.control) != (new.window, new.control)
            or old.right != new.right or new.tail_distance is None or old.tail_distance != new.tail_distance
            or not new.left.strip() or (new.left == old.left and new.head_distance==old.head_distance)):
        return False
    # An empty field is also the baseline before an editor restores a draft.
    if not old.left and not (observed or native_ended):
        return False
    if old.head_distance is not None and old.head_distance==new.head_distance:
        if new.left.startswith(old.left):
            return True
        return bool(native_ended and not old.left.startswith(new.left) and len(new.left)<256)
    if old.head_distance is None or new.head_distance is None:
        return False
    # A clipped window must actually advance within this editor. Relate the
    # remaining old text to that displacement. Large unanchored pastes need
    # a separate insertion notification, never a single coincidental character.
    shift=new.head_distance-old.head_distance
    retained=old.left[shift:]
    return shift>0 and len(retained)>=16 and new.left.startswith(retained) and len(new.left)>len(retained)


def moved_inside_text(old, new, anchor_matches=None):
    if (not old or not new or (old.window,old.control)!=(new.window,new.control)
            or old.composing or new.composing or not new.left.strip() or not new.right.strip()
            or new.rect[3]<1 or None in (old.head_distance,new.head_distance,old.tail_distance,new.tail_distance)):
        return False
    left = old.left + old.right
    right = new.left + new.right
    if old.head_distance + len(old.left) == new.head_distance + len(new.left):
        return False
    if old.head_distance + len(left) + old.tail_distance != new.head_distance + len(right) + new.tail_distance:
        return False
    start = max(old.head_distance, new.head_distance)
    end = min(old.head_distance+len(left), new.head_distance+len(right))
    if start >= end:
        return anchor_matches is not None and anchor_matches(old,new) is True
    return left[start-old.head_distance:end-old.head_distance] == right[start-new.head_distance:end-new.head_distance]


def needs_insert_evidence(old, new):
    if not new or not new.chromium or new.rect[3]<1 or not new.left.strip() or new.tail_distance is None:
        return False
    if not old or (old.window,old.control)!=(new.window,new.control):
        return True
    if (len(new.left)>=256 and new.head_distance and new.right==old.right
            and (old.head_distance is None or new.head_distance>old.head_distance)
            and new.tail_distance==old.tail_distance):
        return True
    return len(new.left)+len(new.right)>len(old.left)+len(old.right)


def settled_chromium_insert(old, new, pending, now):
    """Match a short insertion when the provider reports the new text ahead of the caret."""
    if (not old or not new or not old.chromium or not new.chromium or old.composing or new.composing
            or (old.window, old.control) != (new.window, new.control)
            or old.tail_distance != 0 or new.tail_distance != 0):
        return False, None
    if pending:
        base, deadline, owner, seen, suffix = pending
        whole=new.left+new.right
        if (now<=deadline and owner==(new.window,new.control) and len(whole)<256 and
                len(new.right)<64 and whole.startswith(base) and whole.endswith(suffix) and len(whole)>len(base)+len(suffix)):
            # Intermediate UIA reads can miss characters still being committed.
            # Require all previously observed characters in order to rule out
            # replacement by an unrelated short draft.
            remaining=iter(whole)
            if not all(ch in remaining for ch in seen): return False,None
            if new.right==suffix: return True,None
            return False,pending
    if (new.right!=old.right and new.right.endswith(old.right) and new.left.startswith(old.left)
            and len(new.right)<64 and len(old.left)+len(old.right)<len(new.left)+len(new.right)<256):
        text = new.left + new.right
        if text.strip():
            return False, (old.left, now + .25, (old.window,old.control), text,old.right)
    return False, None


