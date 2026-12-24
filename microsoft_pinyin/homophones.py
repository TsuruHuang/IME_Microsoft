"""Look up same-sound words and single-letter Pinyin mistakes in the current draft."""
from collections import defaultdict
from functools import lru_cache
from importlib.metadata import distribution
import logging
import re

import jieba
from pypinyin import Style, lazy_pinyin, pinyin


HAN = re.compile(r"[\u3400-\u9fff]+")
LITERAL = re.compile(r"“[^”]*(?:”|$)|「[^」]*(?:」|$)|‘[^’]*(?:’|$)|\"[^\"]*(?:\"|$)|`[^`]*(?:`|$)")
CLOZE = (
    "根据句中的前后文做中文选词填空，从备选词中选择唯一最贴切的词，使句子通顺。"
    "仅输出选择的中文词语，放在 text 字段中。若上下文不足或多个选项均可成立，填空字符串。"
)

FUNCTION_TAGS = ("y", "u", "p", "c", "d")


@lru_cache(maxsize=1)
def character_readings():
    """Rank dictionary characters by frequency, discounting secondary pronunciations."""
    readings=defaultdict(list)
    with distribution("jieba").locate_file("jieba/dict.txt").open(encoding="utf-8") as words:
        for line in words:
            word,count,_=line.split()
            if len(word)!=1 or not HAN.fullmatch(word) or int(count)<300:
                continue
            for rank,sound in enumerate(pinyin(word,style=Style.NORMAL,heteronym=True)[0]):
                weight=int(count) if rank==0 else int(count)*.05
                readings[sound].append((weight,word))
    return {sound: sorted(words,reverse=True) for sound,words in readings.items()}


def grammar_slots(text,following,protected):
    """Rank ambiguous grammatical tokens for contextual review."""
    import jieba.posseg as pos
    full=text+following
    offset=0
    candidates=[]
    for word,tag in pos.cut(full,HMM=False):
        start=offset
        offset+=len(word)
        if start>=len(text): break
        # Jieba prefixes for particles, auxiliaries, prepositions, conjunctions and adverbs.
        if len(word)>1 and tag.startswith(("a","d","z")) and pos.dt.word_tag_tab.get(word[-1],"").startswith("u"):
            start = offset - 1
            word, tag = word[-1], pos.dt.word_tag_tab[word[-1]]
        if start >= len(text) or len(word)!=1 or not HAN.fullmatch(word) or not tag.startswith(FUNCTION_TAGS):
            continue
        if any(begin<=start<end for begin,end in protected): continue
        reading=lazy_pinyin(word)[0]
        others=[(weight,ch) for weight,ch in character_readings().get(reading,()) if ch!=word]
        if not others: continue
        ratio=others[0][0]/(jieba.get_FREQ(word) or 1)
        if ratio<.05: continue
        grammatical = [(w,ch) for w,ch in others if pos.dt.word_tag_tab.get(ch,"").startswith(FUNCTION_TAGS)]
        if grammatical:
            others = grammatical
        others = [(w,ch) for w,ch in others if w >= others[0][0] * .05]
        rank=(ratio,bool(full[offset:].strip("。，！？,.!? ")),start)
        candidates.append((rank,(start,[word,*[ch for _,ch in others[:2]]])))
    candidates.sort(key=lambda entry:entry[0],reverse=True)
    return [site for _,site in candidates]


def grammar_slot(text,following,protected):
    sites=grammar_slots(text,following,protected)
    return sites[0] if sites else None


@lru_cache(maxsize=1)
def lexicon():
    jieba.setLogLevel(logging.WARNING)
    readings = defaultdict(list)
    with distribution("jieba").locate_file("jieba/dict.txt").open(encoding="utf-8") as words:
        for line in words:
            word,count,tag = line.split()
            if len(word)!=2 or not HAN.fullmatch(word):
                continue
            count=int(count)
            if count>=200 and not tag.startswith(("nr","ns","nt","nz")):
                readings[tuple(lazy_pinyin(word))].append((count,word))
    return readings


def one_key_apart(a,b):
    """One letter insertion, deletion, substitution, or adjacent transposition."""
    if a==b or abs(len(a)-len(b))>1:
        return False
    if len(a)>len(b):
        a,b=b,a
    i=next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y),len(a))
    if len(a)!=len(b):
        return a[i:]==b[i+1:]
    return a[i+1:]==b[i+1:] or (a[i:i+2]==b[i:i+2][::-1] and a[i+2:]==b[i+2:])


@lru_cache(maxsize=1)
def neighbor_index():
    index=defaultdict(list)
    for syllables,words in lexicon().items():
        if len(syllables)==2:
            for i in (0,1):
                index[i,syllables[i]].append((syllables[1-i],words))
    return index


def ambiguous_words(text,previous="",following="",observed=None, *, common_verbs=False):
    readings=lexicon()
    protected=[m.span() for m in LITERAL.finditer(text)]
    candidates=[]
    for run in HAN.finditer(text):
        clause=run.group()
        for word,i,end in jieba.tokenize(clause,HMM=False):
            freq=jieba.get_FREQ(word) or 0
            start=run.start()+i
            surrounding=previous+text[:start]+" "+text[start+len(word):]+following
            options=[]
            if len(word)==2 and len(surrounding.strip())>=2:
                sound=tuple(lazy_pinyin(word))
                for f,w in readings.get(sound,()):
                    if w!=word and (w in surrounding or (0<freq<=500 and f>=8*freq)):
                        options.append((w in surrounding,True,f,w))
                # Common verbs can have a less frequent homophone with a different
                # object. Only consider established same-sound verbs sharing a character.
                if common_verbs and not options and freq >= 1000 and len(surrounding.strip()) >= 4:
                    import jieba.posseg as posseg
                    tags = posseg.dt.word_tag_tab
                    if tags.get(word, "").startswith("v"):
                        options.extend((False, True, f, w) for f, w in readings.get(sound, ())
                                       if w != word and f >= max(1000, freq / 8)
                                       and any(a == b for a, b in zip(w, word))
                                       and tags.get(w, "").startswith("v"))
                if len(sound)==2 and (0<freq<=150 or observed and observed[0]==word):
                    for pos in (0,1):
                        for other,words in neighbor_index()[pos,sound[pos]]:
                            if not one_key_apart(sound[1-pos],other): continue
                            for f,w in words:
                                if w[pos]==word[pos] and (w in surrounding or f>=8*max(1,freq)):
                                    options.append((w in surrounding,False,f,w))
            if options:
                options.sort(reverse=True)
                mentioned,exact,f,_=options[0]
                rank=(mentioned,2 if exact else 1,f/max(1,freq))
                choices=[opt[-1] for opt in options[:3] if opt[:2]==(mentioned,exact)]
            elif len(word) == 1 and len(surrounding.strip()) >= 2:
                # Unusual single-character homophones of a very common dictionary word.
                # The same contextual votes apply as for two-character alternatives.
                sounds = character_readings().get(lazy_pinyin(word)[0], ())
                if not sounds or sounds[0][1] == word or sounds[0][0] < max(5 * freq, .005 * jieba.dt.total):
                    continue
                choices = [sounds[0][1]]
                rank = (False, 0, sounds[0][0] / max(1, freq))
            else:
                continue
            recent=bool(observed and word==observed[0] and start+len(word)==len(text))
            score=(recent,*rank)
            if not any(a<start+len(word) and start<b for a,b in protected):
                # Retain a bounded local clause. Commas often separate unrelated actions.
                left=clause[max(0,i-40):i]
                right=clause[end:end+40]
                candidates.append((score,(start,word,choices,left,right)))
    candidates.sort(key=lambda entry:entry[0],reverse=True)
    return [site for _,site in candidates]


def ambiguous_word(text,previous="",following="",observed=None):
    words=ambiguous_words(text,previous,following,observed)
    return words[0] if words else None


def alternate_spellings(pair):
    """Dictionary words sharing one character and exact or one-key-away pronunciation."""
    sounds = lazy_pinyin(pair)
    minimum = max(200, 8 * (jieba.get_FREQ(pair) or 0))
    candidates = {}
    for fixed in (0, 1):
        other = 1 - fixed
        for sound, words in neighbor_index()[fixed, sounds[fixed]]:
            exact = sounds[other] == sound
            if not exact and not one_key_apart(sounds[other], sound):
                continue
            for frequency, word in words:
                if word[fixed] == pair[fixed] and word != pair and frequency >= minimum:
                    candidates[word] = (exact, frequency)
    return candidates


def split_words(text, protected):
    """New dictionary words formed across a segment boundary. Keep established neighbours intact."""
    sites = []
    for run in HAN.finditer(text):
        segments = list(jieba.tokenize(run.group(), HMM=False))
        for (first, _, boundary), (second, _, _) in zip(segments, segments[1:]):
            if len(first) != 1 or len(second) != 1:
                continue
            start = run.start() + boundary - 1
            if any(a < start + 2 and start < b for a,b in protected):
                continue
            pair = text[start:start + 2]
            if jieba.get_FREQ(pair):
                continue
            alts = [(rank, word) for word,rank in alternate_spellings(pair).items()]
            if alts:
                alts.sort(reverse=True)
                sites.append((alts[0][0], start, pair, [w for _,w in alts[:3]]))
    return [(start, word, options) for _,start,word,options in sorted(sites, reverse=True)[:2]]
