"""Continuity Lab v3.0.0 · 57d70b5f42610da94ae45893acd9348655aad552.
Council vendoring: only the canonical JSON/validation primitives from
cl2_codec.py and v3/map.py (Index and token helpers, verbatim below). No
archive bootstrap, policy, benchmark runner, model or dispatcher is imported.
"""
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from functools import wraps


class Defer(ValueError):
    pass


def need(ok, msg):
    if not ok:
        raise Defer(msg)


def guarded(fn):
    @wraps(fn)
    def call(*a, **kw):
        try:
            return fn(*a, **kw)
        except Defer:
            raise
        except (
            KeyError,
            TypeError,
            IndexError,
            ValueError,
            RecursionError,
            OverflowError,
            AttributeError,
        ) as exc:
            raise Defer(fn.__name__ + ": invalid encoding") from exc

    return call


def enc(x):
    return json.dumps(
        x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def hashof(x):
    return sha(enc(x))


def unique(pairs):
    x = dict(pairs)
    need(len(x) == len(pairs), "duplicate key")
    return x


def badnum(x):
    raise Defer("nonfinite")


@guarded
def parse(s):
    x = json.loads(s, object_pairs_hook=unique, parse_constant=badnum)
    enc(x)
    return x


STOP = set(
    "and for the what was where when which were are our how with who has had that use now its from should does can did may any have you would then key after about previously they this before their into".split()
)


def tokens(s):
    return [
        t
        for t in re.findall(r"[\w-]+", s.casefold().replace("_", " "))
        if len(t) > 1 and t not in STOP
    ]


def names(s):
    return {
        t.casefold()
        for t in re.findall(r"\b(?:[A-Z][\w-]+|\w+-\w*[0-9]\w*)\b", s)
        if t.casefold()
        not in STOP
        | {
            "keep",
            "control",
            "during",
            "run",
            "please",
            "hold",
            "only",
            "rule",
            "note",
            "tell",
            "include",
        }
    }


class Index:
    """Rebuildable in RAM from verified originals. Never treat a text match as authority."""

    def __init__(self, rows, *, until=None, missing=()):
        self.rows = {}
        self.refs = {}
        self.functions = {}
        self.lex = {}
        self.df = Counter()
        self.neighbors = defaultdict(set)
        self.by_key = defaultdict(set)
        self.keys = {}
        self.current = {}
        self.changes = []
        self.ambiguities = []
        self.missing = set(missing)
        self._pair = None
        last = 0
        tools = {}
        for r in rows:
            n = r["store_id"]
            need(type(n) is int and n > last, "event order")
            last = n
            if until is not None and n > until:
                break
            if n in self.missing:
                continue
            for call in r.get("tool_calls", []):
                tools[call["id"]] = (n, call["function"])
            if r["role"] == "assistant" and not r["content"]:
                continue
            text = r["content"]
            label = r["role"]
            detail = ""
            if r["role"] == "tool":
                origin, fn = tools.get(r["tool_call_id"], (None, None))
                if not fn:
                    self.missing.add(n)
                    continue
                self.functions[n] = (origin, fn)
                label = fn["name"]
                try:
                    args = parse(fn["arguments"])
                except Defer:
                    args = {}
                if type(args) is dict:
                    detail = " ".join(
                        str(args[k])[:48] for k in ("subject", "stream", "scope") if k in args
                    )
            elif text.startswith("CONTROL "):
                label = "user control"
            self.rows[n] = r
            self.refs[n] = (hashof(r), label, detail)
            self.lex[n] = Counter(tokens(text + " " + label + " " + detail))
            self.df.update(self.lex[n].keys())
            self.keys[n] = names(text + " " + detail)
            for k in self.keys[n]:
                self.by_key[k].add(n)
            if r["role"] == "user":
                self._record(n, text)
        self.length = {i: sum(t.values()) for i, t in self.lex.items()}
        self.mean = sum(self.length.values()) / max(1, len(self.length)) or 1

    def _assign(self, n, person, key, value, condition="", extra=()):
        prior = self.fact(person, key)
        before = prior["source"] if prior else None
        sources = sorted({n, *extra, *(prior["events"] if prior else [])})
        if len(sources) > 32:
            self.ambiguities.append(n)
            sources = sources[-32:]
        item = dict(
            subject=person,
            relation=key,
            value=value,
            condition=condition,
            source=n,
            previous=before,
            events=sources,
        )
        self.changes.append(item)
        self.current[(person.casefold(), key.casefold())] = item
        for source in sources:
            if source != n:
                self.neighbors[source].add(n)
                self.neighbors[n].add(source)

    def _record(self, n, t):
        exception = re.fullmatch(
            r"For ([\w-]+), normally choose ([\w-]+) unless ([\w-]+) attends; then choose ([\w-]+)\.",
            t,
            re.I,
        )
        if exception:
            scope, default, person, alternative = exception.groups()
            self._assign(n, scope, "exception", person, [default, alternative])
            return
        presence = re.fullmatch(r"([\w-]+) is (attending|absent)\.", t, re.I)
        if presence:
            self._assign(n, presence[1], "attendance", presence[2].lower())
            return
        prior_pair = self._pair
        self._pair = None
        pair = re.fullmatch(r"(\w+) chairs (\w+); (\w+) chairs (\w+)\.", t, re.I)
        if pair:
            a, x, b, y = pair.groups()
            if a.casefold() == b.casefold() or x.casefold() == y.casefold():
                self.ambiguities.append(n)
                return
            self._assign(n, a, "chairs", x)
            self._assign(n, b, "chairs", y)
            self._pair = (a, b, n)
            return
        swap = re.fullmatch(
            r"(?:(\w+) and (\w+)|They) (?:swapped|traded) (panels|chairs|rooms)\.", t, re.I
        )
        if swap:
            if swap[3].lower() == "rooms":
                return
            who = (
                (swap[1], swap[2])
                if swap[1]
                else prior_pair[:2]
                if prior_pair and prior_pair[2] == n - 1
                else ()
            )
            facts = [self.fact(person, "chairs") for person in who]
            if len(facts) != 2 or not all(facts) or facts[0] == facts[1]:
                self.ambiguities.append(n)
                return
            for idx, person in enumerate(who):
                self._assign(
                    n, person, "chairs", facts[1 - idx]["value"], extra=[facts[1 - idx]["source"]]
                )
            self._pair = (*who, n)
            return
        include = re.fullmatch(
            r"For whichever panel (\w+) chairs(?: on the day)?, (?:add|include) my (\w+), (.+)\.",
            t,
            re.I,
        )
        if include:
            self._assign(n, include[2], "follow-chair", include[1], include[3])
            return
        pref = re.fullmatch(
            r"For ([\w-]+), (?:I prefer ([-\w ]+)|use ([-\w ]+) instead)\.", t, re.I
        )
        if pref:
            self._assign(n, pref[1], "preference", pref[2] or pref[3])
            return
        diag = re.fullmatch(r"For ([\w-]+), (rule out|reopen) ([\w-]+) because (.+)\.", t, re.I)
        if diag:
            subject, verb, finding, why = diag.groups()
            pred = "diagnosis:" + finding
            previous = self.fact(subject, pred)
            if verb.lower() == "reopen" and (not previous or previous["condition"] == why):
                self.ambiguities.append(n)
                return
            self._assign(
                n, subject, pred, "disproved" if verb.lower() == "rule out" else "open", why
            )
            return
        duty = re.fullmatch(r"For ([\w-]+), (promise|cancel|complete) (.+)\.", t, re.I)
        if duty:
            self._assign(n, duty[1], "commitment:" + duty[3], duty[2].lower())
            return
        link = re.fullmatch(
            r"([\w-]+) (owns|leads|uses|depends on|reports to|is assigned to) ([\w-]+)\.", t, re.I
        )
        if link:
            self._assign(n, link[1], link[2], link[3])
            return
        if re.fullmatch(r"(?:They|It|That one) (?:changed|traded|swapped|moved).*", t, re.I):
            self.ambiguities.append(n)

    def fact(self, subject, relation):
        return self.current.get((subject.casefold(), relation.casefold()))

    def assignment(self, field):
        rule = self.fact(field, "follow-chair")
        person = self.fact(rule["value"], "chairs") if rule else None
        if not person or self.ambiguities or self.missing:
            return None
        return dict(
            value=person["value"],
            detail=rule["condition"],
            events=sorted(set(rule["events"] + person["events"])),
            source=person["source"],
        )

    def search(self, question, *, take=5, hops=2, limit=14):
        need(
            type(hops) is int
            and 0 <= hops <= 3
            and type(limit) is type(take) is int
            and 0 < take <= limit <= 32,
            "search bounds",
        )
        terms = set(tokens(question))
        population = len(self.lex)
        scores = []
        for n, tf in self.lex.items():
            common = terms & tf.keys()
            if not common:
                continue
            bm = sum(
                math.log(1 + (population - self.df[w] + 0.5) / (self.df[w] + 0.5))
                * tf[w]
                * 2.2
                / (tf[w] + 1.2 * (0.25 + 0.75 * self.length[n] / self.mean))
                for w in sorted(common)
            )
            scores.append((bm, n))
        scores.sort(reverse=True)
        chosen = [n for _, n in scores[:take]]
        layers = [chosen[:]]
        pending = set(chosen)
        omitted = set(self.missing)
        for _ in range(hops):
            links = set()
            for n in pending:
                links.update(self.neighbors[n])
                for key in self.keys[n]:
                    links.update(self.by_key[key])
            ranked = sorted(
                links - set(chosen),
                key=lambda n: (len(self.keys[n] & names(question)), n),
                reverse=True,
            )
            new = ranked[: limit - len(chosen)]
            omitted.update(ranked[len(new) :])
            chosen.extend(new)
            if not new:
                break
            pending = set(new)
            layers.append(new)
        rest = [x for _, x in scores if x not in chosen]
        chosen += rest[: limit - len(chosen)]
        omitted.update(set(rest) - set(chosen))
        omitted -= set(chosen)
        return dict(
            ids=chosen,
            hops=layers,
            partial=bool(omitted or self.ambiguities),
            omitted=sorted(omitted),
            status="range exceeded"
            if omitted
            else ("candidate sources only" if chosen else "none found in searched scope"),
        )

    def catalog(self, cap=4096):
        need(0 < cap <= 4096, "map cap")
        out = []
        for n, (_, label, detail) in self.refs.items():
            row = dict(ref=n, topic=label[:52], subject=detail)
            if len(enc(out + [row])) > cap:
                break
            out.append(row)
        return out

    def read(self, n):
        need(
            type(n) is int and n in self.rows and hashof(self.rows[n]) == self.refs[n][0],
            "bad or stale reference",
        )
        return self.rows[n]

    def excerpt(self, n, question, limit=440):
        need(32 <= limit <= 1200, "excerpt bound")
        row = self.read(n)
        text = row["content"]
        terms = set(tokens(question))
        hits = (m for m in re.finditer(r"[\w-]+", text) if m[0].casefold() in terms)
        match = max(
            hits,
            key=lambda m: (any(c.isdigit() for c in m[0]), len(m[0]), -m.start()),
            default=None,
        )
        start = max(0, match.start() - limit // 3) if match and len(text) > limit else 0
        end = min(len(text), start + limit)
        return dict(
            event=n,
            role=row["role"],
            start=start,
            end=end,
            quote=text[start:end],
            partial=(start != 0 or end != len(text)),
            binding=self.refs[n][0],
        )

    @guarded
    def expand(self, ref):
        n = ref["event"]
        r = self.read(n)
        i, j = ref["start"], ref["end"]
        need(
            ref["binding"] == self.refs[n][0]
            and type(i) is type(j) is int
            and 0 <= i < j <= len(r["content"])
            and j - i <= 1200
            and r["content"][i:j] == ref["quote"],
            "invalid span",
        )
        return r["content"][i:j]
