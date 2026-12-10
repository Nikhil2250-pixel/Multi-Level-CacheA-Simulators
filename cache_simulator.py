"""Multi-Level Cache Hierarchy Simulator - single file (engine + PySide6 GUI).
Run:  pip install PySide6   then   python cache_simulator.py

Part 1: simulation engine.  Part 2: GUI.

Core engine: multi-level cache hierarchy simulator with write policies, 3C miss analysis
and plain-English explanations (no GUI code)."""
import random
from collections import OrderedDict


class CacheLevel:
    def __init__(self, name, size_kb, block, assoc, latency, policy="LRU", seed=1):
        self.name, self.block, self.latency, self.policy = name, block, latency, policy
        self.size = int(size_kb * 1024)
        self.assoc = max(1, min(assoc, self.size // block))
        self.num_sets = max(1, self.size // (block * self.assoc))
        self.rng = random.Random(seed)
        self.reset()

    def reset(self):
        self.sets = [OrderedDict() for _ in range(self.num_sets)]    # tag -> dirty flag
        self.hits = self.misses = self.evictions = 0

    def split(self, addr):
        blk = addr // self.block
        return blk % self.num_sets, blk // self.num_sets             # (set index, tag)

    def base(self, idx, tag):
        return (tag * self.num_sets + idx) * self.block

    def lookup(self, addr):
        idx, tag = self.split(addr)
        s = self.sets[idx]
        if tag in s:
            if self.policy == "LRU":
                s.move_to_end(tag)
            self.hits += 1
            return True
        self.misses += 1
        return False

    def fill(self, addr, dirty=False):
        """Insert a block; returns the evicted (base_addr, dirty) or None."""
        idx, tag = self.split(addr)
        s = self.sets[idx]
        if tag in s:
            s[tag] = s[tag] or dirty
            return None
        victim = None
        if len(s) >= self.assoc:
            vt = self.rng.choice(list(s.keys())) if self.policy == "Random" else next(iter(s))
            victim = (self.base(idx, vt), s.pop(vt))
            self.evictions += 1
        s[tag] = dirty
        return victim

    def set_dirty(self, addr):
        idx, tag = self.split(addr)
        if tag in self.sets[idx]:
            self.sets[idx][tag] = True

    @property
    def accesses(self):
        return self.hits + self.misses

    @property
    def hit_rate(self):
        return self.hits / self.accesses if self.accesses else 0.0


class Hierarchy:
    def __init__(self, levels, mem_latency, write_back=True, write_allocate=True):
        self.levels, self.mem_latency = levels, mem_latency
        self.write_back, self.write_allocate = write_back, write_allocate
        self.reset()

    def reset(self):
        for l in self.levels:
            l.reset()
        self.mem_accesses = self.mem_writes = self.total_cycles = self.reads = self.writes = 0
        self.writebacks = [0] * len(self.levels)
        self.miss3 = [0, 0, 0]                                       # compulsory, capacity, conflict (L1)
        self.seen, self.shadow, self.last = set(), OrderedDict(), None
        self.cap_blocks = max(1, self.levels[0].size // self.levels[0].block)

    def _push_down(self, i, victim, ev):
        base, dirty = victim
        ev.append((self.levels[i].name, base, dirty))
        if not dirty:
            return
        self.writebacks[i] += 1
        if i + 1 < len(self.levels):                                 # dirty victim moves one level down
            v = self.levels[i + 1].fill(base, dirty=True)
            if v:
                self._push_down(i + 1, v, ev)
        else:
            self.mem_writes += 1

    def access(self, addr, is_write=False):
        """Returns (served level index, cycles); index == len(levels) means main memory."""
        L, n, cycles, steps, served = self.levels, len(self.levels), 0, [], len(self.levels)
        for i, l in enumerate(L):
            cycles += l.latency
            idx, tag = l.split(addr)
            hit = l.lookup(addr)
            steps.append((l.name, idx, tag, hit))
            if hit:
                served = i
                break
        if served == n:
            cycles += self.mem_latency
            self.mem_accesses += 1
        blk = addr // L[0].block
        miss = None
        if served > 0:                                               # classify the L1 miss (3C model)
            k = 0 if blk not in self.seen else (1 if blk not in self.shadow else 2)
            miss = ("compulsory", "capacity", "conflict")[k]
            self.miss3[k] += 1
        self.seen.add(blk)
        if blk in self.shadow:
            self.shadow.move_to_end(blk)
        else:
            self.shadow[blk] = 1
            if len(self.shadow) > self.cap_blocks:
                self.shadow.popitem(last=False)
        ev, filled = [], []
        alloc = (not is_write) or self.write_allocate
        if alloc:
            for i in reversed(range(served)):
                v = L[i].fill(addr)
                filled.append(L[i].name)
                if v:
                    self._push_down(i, v, ev)
        mem_w, dirty_lvl = False, None
        if is_write:
            tgt = 0 if alloc else served
            if self.write_back and tgt < n:
                L[tgt].set_dirty(addr)
                dirty_lvl = L[tgt].name
            else:
                self.mem_writes += 1
                mem_w = True
        self.writes += is_write
        self.reads += not is_write
        self.total_cycles += cycles
        self.last = dict(addr=addr, block=blk, write=is_write, steps=steps, served=served, cycles=cycles, miss=miss,
                         filled=filled, ev=ev, mem_write=mem_w, dirty=dirty_lvl, alloc=alloc)
        return served, cycles

    def amat_formula(self):
        val = float(self.mem_latency)
        for lvl in reversed(self.levels):
            val = lvl.latency + (1 - lvl.hit_rate) * val
        return val


MISS_TEXT = {
    "compulsory": "Compulsory (cold) miss: this block has never been touched before, so no cache could have had it.",
    "capacity": "Capacity miss: the L1 is too small to keep everything in use - even a fully-associative cache of the same size would have missed.",
    "conflict": "Conflict miss: a fully-associative cache of this size would have hit, but too many blocks map to the same set here.",
}


def explain(h, last):
    """Plain-English walk-through of one access: list of (kind, text)."""
    L, out = h.levels, []
    a, l0 = last["addr"], h.levels[0]
    out.append(("head", f"{'WRITE' if last['write'] else 'READ'} address 0x{a:X}"))
    out.append(("info", f"Block number = {a} ÷ {l0.block} B = {last['block']} (byte offset {a % l0.block} inside the block)."))
    for name, idx, tag, hit in last["steps"]:
        out.append(("hit" if hit else "miss", f"{name}: set {idx}, tag 0x{tag:X} → {'HIT' if hit else 'MISS'}"))
    if last["served"] == len(L):
        out.append(("miss", f"Missed in every cache → fetched from main memory (+{h.mem_latency} cycles)."))
    served = "main memory" if last["served"] == len(L) else L[last["served"]].name
    out.append(("note", f"Served by <b>{served}</b> in <b>{last['cycles']} cycles</b> (all lookups on the way are added up)."))
    if last["miss"]:
        out.append(("info", MISS_TEXT[last["miss"]]))
    if last["filled"]:
        out.append(("fill", "Block copied into " + ", ".join(reversed(last["filled"])) + " so the next access can hit."))
    for lvl, base, dirty in last["ev"]:
        out.append(("evict", f"{lvl} had to evict block 0x{base:X} to make room" +
                    (" - it was <b>dirty</b>, so it is written back one level down." if dirty else " - it was clean, so it is simply dropped.")))
    if last["write"]:
        if last["mem_write"]:
            out.append(("note", "Write-through (or no-allocate): the data is also sent to main memory."))
        elif last["dirty"]:
            out.append(("note", f"Write-back: only {last['dirty']} is updated and its line marked dirty (D); memory is updated later on eviction."))
    return out


def parse_ops(text):
    """'0x40 R:128 W:0x80' -> [(addr, is_write)]. Plain numbers are reads."""
    ops = []
    for tok in text.replace(",", " ").split():
        w = False
        if tok[0] in "RrWw":
            w, tok = tok[0] in "Ww", tok[1:].lstrip(":")
        for base in (0, 10):
            try:
                ops.append((int(tok, base), w))
                break
            except ValueError:
                continue
    return ops


def generate(kind, n, space_kb, stride=64, ws_kb=16, seed=42, custom=""):
    rng = random.Random(seed)
    space = max(64, int(space_kb * 1024))
    if kind == "Custom list":
        return [a for a, _ in parse_ops(custom)]
    if kind == "Sequential scan":
        return [(i * 4) % space for i in range(n)]
    if kind == "Strided access":
        return [(i * stride) % space for i in range(n)]
    if kind == "Uniform random":
        return [rng.randrange(0, space, 4) for _ in range(n)]
    if kind == "Loop (temporal locality)":
        ws = max(64, int(ws_kb * 1024))
        return [(i * 4) % ws for i in range(n)]
    if kind == "Hotspot (80/20)":
        hot = max(64, space // 10)
        return [rng.randrange(0, hot, 4) if rng.random() < 0.8 else rng.randrange(0, space, 4) for _ in range(n)]
    if kind == "Matrix row-major":
        return [(i % 16384) * 4 for i in range(n)]
    if kind == "Matrix column-major":
        N = 128
        return [(((i % N) * N) + ((i // N) % N)) * 4 for i in range(n)]
    raise ValueError(kind)


def make_ops(kind, n, space_kb, stride, ws_kb, seed, custom, write_pct=0):
    if kind == "Custom list":
        return parse_ops(custom)
    rng = random.Random(seed + 7)
    return [(a, rng.random() * 100 < write_pct) for a in generate(kind, n, space_kb, stride, ws_kb, seed)]


WORKLOADS = ["Sequential scan", "Strided access", "Uniform random", "Loop (temporal locality)",
             "Hotspot (80/20)", "Matrix row-major", "Matrix column-major", "Custom list"]

# Small, easy-to-reason-about machine used by the guided tour (L1 = 8 sets x 2 ways x 64 B).
TEACH = dict(mem=200, cfgs=[dict(name="L1", size=1, block=64, assoc=2, lat=4, pol="LRU"),
                            dict(name="L2", size=4, block=64, assoc=4, lat=12, pol="LRU"),
                            dict(name="L3", size=16, block=64, assoc=8, lat=40, pol="LRU")])

SCENARIOS = [
    dict(name="1 · Spatial locality", ops=" ".join(str(i * 4) for i in range(18)),
         desc="Sequential 4-byte reads. The first access misses everywhere, but it loads a whole 64-byte block - so the next 15 reads are L1 hits. Watch the tag/index/offset bits: only the offset changes."),
    dict(name="2 · Temporal locality", ops="0 64 128 " * 4,
         desc="Three blocks reused again and again. After the cold misses, everything stays in L1 and every access takes just 4 cycles."),
    dict(name="3 · Conflict misses", ops="0 512 1024 " * 3,
         desc="Blocks 0, 512 and 1024 all map to L1 set 0, but a set only has 2 ways. They keep evicting each other (LRU thrashing) even though L1 is mostly empty - that is a conflict miss. L2 catches them, so the cost is 16 cycles, not 256."),
    dict(name="4 · Capacity misses", ops=(" ".join(str(i * 64) for i in range(32)) + " ") * 2,
         desc="A 2 KB array scanned twice with a 1 KB L1. By the time the second pass starts, the early blocks have been pushed out - the working set simply does not fit (capacity miss). L2 (4 KB) holds it all."),
    dict(name="5 · Write-back", ops="W:0 W:4 W:8 R:512 R:1024 R:0",
         desc="Writes only mark the L1 line dirty (D) - memory is not touched. When two other blocks in the same set arrive, the dirty block is evicted and written back to L2."),
    dict(name="6 · Write-through", ops="W:0 W:4 W:8 R:512 R:1024 R:0", wb=False,
         desc="Same accesses, but with write-through: every write is also sent to main memory, so lines are never dirty and evictions are free - at the cost of memory traffic."),
]


# ======================================================================
# Part 2: GUI
# ======================================================================
import sys, csv
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QAbstractTableModel, QVariantAnimation, QEasingCurve, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QBrush, QFont, QLinearGradient, QPainterPath
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QFrame, QGroupBox, QFormLayout, QSpinBox, QComboBox, QPushButton, QTabWidget, QTableView,
    QTableWidget, QTableWidgetItem, QPlainTextEdit, QSplitter, QScrollArea, QFileDialog, QHeaderView,
    QAbstractItemView, QProgressBar, QMessageBox, QGraphicsDropShadowEffect, QTextBrowser, QListWidget)

THEMES = {
    "Teal": dict(c=dict(bg="#eef2f1", panel="#ffffff", card="#f6f9f8", line="#b5c4c1", text="#1e2a28", mute="#5b6b68", accent="#00796b", accent2="#00594f",
                        btn="#e3ebe9", btnh="#d6e2df", tab="#dde7e5", alt="#f3f7f6", sel="#cde8e3", hdr="#e6eeec",
                        cyan="#00796b", green="#2e7d32", amber="#c2620a", red="#b23b3b", pink="#6a4c93"),
                 lv=["#00796b", "#c2620a", "#6a4c93", "#b23b3b"]),
    "Maroon": dict(c=dict(bg="#f4efee", panel="#ffffff", card="#faf6f5", line="#c9b8b5", text="#2b2221", mute="#6e5f5c", accent="#8e2f3c", accent2="#6d2230",
                          btn="#eadfdd", btnh="#e0d2cf", tab="#e6dad8", alt="#f8f3f2", sel="#ecd3d6", hdr="#eee4e2",
                          cyan="#8e2f3c", green="#2f6f4e", amber="#b8730f", red="#a83232", pink="#5d4a8a"),
                   lv=["#8e2f3c", "#2f6f4e", "#b8730f", "#555555"]),
    "Blue": dict(c=dict(bg="#f0f0f0", panel="#ffffff", card="#fafafa", line="#bdbdbd", text="#202020", mute="#5f5f5f", accent="#2f5f9e", accent2="#234c80",
                        btn="#e6e6e6", btnh="#dcdcdc", tab="#e2e2e2", alt="#f5f5f5", sel="#cfe0f5", hdr="#ececec",
                        cyan="#2f6fb0", green="#3d8b40", amber="#c0771f", red="#b94a48", pink="#8a5a9e"),
                 lv=["#2f6fb0", "#3d8b40", "#c0771f", "#b94a48"]),
    "Dark": dict(c=dict(bg="#1e2124", panel="#2a2e33", card="#30353b", line="#464c54", text="#e6e6e6", mute="#9aa3ab", accent="#2e8b87", accent2="#256f6c",
                        btn="#3a4047", btnh="#454c54", tab="#2f343a", alt="#2f3439", sel="#2f5f5c", hdr="#363c43",
                        cyan="#5aa9e6", green="#6cc070", amber="#e0a040", red="#e06c6c", pink="#b48ede"),
                 lv=["#5aa9e6", "#6cc070", "#e0a040", "#e06c6c"]),
}
C = dict(THEMES["Teal"]["c"])
LEVEL_COLORS = list(THEMES["Teal"]["lv"])                              # L1, L2, L3, RAM


def make_qss():
    return f"""
QMainWindow, QWidget#root {{ background:{C['bg']}; }}
QWidget {{ color:{C['text']}; }}
QMenuBar, QMenu, QStatusBar {{ background:{C['bg']}; color:{C['text']}; }}
QMenu::item:selected, QMenuBar::item:selected {{ background:{C['sel']}; }}
QGroupBox {{ border:1px solid {C['line']}; border-radius:3px; margin-top:12px; padding:10px 8px 6px 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left:8px; padding:0 4px; }}
QSpinBox, QComboBox, QPlainTextEdit, QTextBrowser, QListWidget {{ background:{C['panel']}; border:1px solid {C['line']}; border-radius:2px; padding:2px 4px; }}
QComboBox QAbstractItemView {{ background:{C['panel']}; color:{C['text']}; selection-background-color:{C['sel']}; selection-color:{C['text']}; }}
QPushButton {{ background:{C['btn']}; border:1px solid {C['line']}; border-radius:2px; padding:5px 14px; }}
QPushButton:hover {{ background:{C['btnh']}; }}
QPushButton#primary {{ background:{C['accent']}; color:white; border:1px solid {C['accent2']}; font-weight:bold; }}
QPushButton#primary:hover {{ background:{C['accent2']}; }}
QTabWidget::pane {{ border:1px solid {C['line']}; background:{C['panel']}; top:-1px; }}
QTabBar::tab {{ background:{C['tab']}; border:1px solid {C['line']}; border-bottom:none; padding:6px 14px; margin-right:1px; }}
QTabBar::tab:selected {{ background:{C['panel']}; }}
QTableView, QTableWidget {{ background:{C['panel']}; alternate-background-color:{C['alt']}; gridline-color:{C['line']}; border:1px solid {C['line']}; selection-background-color:{C['sel']}; selection-color:{C['text']}; }}
QHeaderView {{ background:{C['panel']}; }}
QHeaderView::section {{ background:{C['hdr']}; padding:4px; border:1px solid {C['line']}; }}
QTableCornerButton::section {{ background:{C['hdr']}; border:1px solid {C['line']}; }}
QListWidget::item:selected {{ background:{C['sel']}; color:{C['text']}; }}
QProgressBar {{ border:1px solid {C['line']}; background:{C['panel']}; max-height:10px; text-align:center; }}
QProgressBar::chunk {{ background:{C['accent']}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ border:none; background:transparent; }}
"""


def shadow(w, blur=28):
    pass


# ----------------------------------------------------------------------------- custom widgets
class Kpi(QFrame):
    def __init__(self, title, color=None):
        super().__init__(); self.setFrameShape(QFrame.StyledPanel)
        self.setStyleSheet(f"QFrame{{background:{C['panel']};border:1px solid {C['line']};}} QLabel{{border:none;}}")
        lay = QVBoxLayout(self); lay.setContentsMargins(10, 6, 10, 6); lay.setSpacing(0)
        self.t = QLabel(title); self.t.setStyleSheet(f"color:{C['mute']};")
        self.v = QLabel("-"); self.v.setStyleSheet("font-size:20px;font-weight:bold;")
        self.s = QLabel(""); self.s.setStyleSheet(f"color:{C['mute']};font-size:11px;")
        for w in (self.t, self.v, self.s): lay.addWidget(w)

    def set(self, fmt, num, sub=""):
        self.v.setText(fmt(num)); self.s.setText(sub)


class HierarchyDiagram(QWidget):
    """Block diagram CPU -> L1 -> L2 -> L3 -> RAM; a glowing packet travels to the level that serves the request."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(190)
        self.nodes, self.served, self.pkt, self.target, self.pcol = [], -1, None, -1, C["cyan"]
        self.anim = QVariantAnimation(self); self.anim.setEasingCurve(QEasingCurve.InOutQuad)
        self.anim.valueChanged.connect(self._tick); self.anim.finished.connect(self._done)
        self.set_nodes([("CPU", "core", None, C["mute"])])

    def _tick(self, v):
        self.pkt = float(v); self.update()

    def _done(self):
        self.pkt, self.served = None, self.target; self.update()

    def set_nodes(self, nodes):
        self.anim.stop(); self.nodes, self.served, self.pkt = nodes, -1, None
        self.update()

    def highlight(self, served_node, animate=False, write=False):
        self.anim.stop(); self.pkt = None; self.target = served_node
        self.pcol = C["amber"] if write else C["cyan"]
        if animate and served_node > 0:
            self.served = -1
            self.anim.setDuration(250 + 170 * served_node); self.anim.setStartValue(0.0)
            self.anim.setEndValue(float(served_node)); self.anim.start()
        else:
            self.served = served_node; self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        n = len(self.nodes); w, h = self.width(), self.height()
        gap = 54; bw = min(190, (w - 40 - gap * (n - 1)) / n); bh = min(h - 30, 128)
        x0 = (w - (bw * n + gap * (n - 1))) / 2; y = (h - bh) / 2
        reach = self.pkt if self.pkt is not None else self.served
        for i, (title, sub, rate, col) in enumerate(self.nodes):
            x = x0 + i * (bw + gap); r = QRectF(x, y, bw, bh)
            lit = reach >= 0 and i <= reach
            is_served = self.pkt is None and i == self.served
            if i > 0:
                ax = x - gap + 6; ay = y + bh / 2
                p.setPen(QPen(QColor(C["cyan"] if lit else C["line"]), 2.5 if lit else 2, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(ax, ay), QPointF(x - 8, ay))
                tri = QPainterPath(); tri.moveTo(x - 4, ay); tri.lineTo(x - 12, ay - 5); tri.lineTo(x - 12, ay + 5)
                p.fillPath(tri, QBrush(QColor(C["cyan"] if lit else C["line"])))
            g = QLinearGradient(r.topLeft(), r.bottomLeft())
            if is_served:
                c = QColor(C["red"] if i == n - 1 else C["green"]); c2 = QColor(c); c2.setAlpha(40); c.setAlpha(80)
                g.setColorAt(0, c); g.setColorAt(1, c2)
            else:
                g.setColorAt(0, QColor(C["panel"])); g.setColorAt(1, QColor(C["card"]))
            p.setBrush(QBrush(g)); p.setPen(QPen(QColor(col if (lit or is_served) else C["line"]), 2 if lit else 1.2))
            p.drawRoundedRect(r, 4, 4)
            p.setPen(QColor(col)); f = QFont(self.font()); f.setPointSize(15); f.setBold(True); p.setFont(f)
            p.drawText(QRectF(x, y + 10, bw, 30), Qt.AlignCenter, title)
            p.setPen(QColor(C["mute"])); f.setPointSize(9 if bw > 150 else 8); f.setBold(False); p.setFont(f)
            p.drawText(QRectF(x + 2, y + 40, bw - 8, 36), Qt.AlignCenter | Qt.TextWordWrap, sub)
            if rate is not None:
                bar = QRectF(x + 14, y + bh - 30, bw - 28, 8)
                p.setPen(Qt.NoPen); p.setBrush(QColor(C["line"])); p.drawRoundedRect(bar, 2, 2)
                p.setBrush(QColor(col)); p.drawRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * rate, 8), 4, 4)
                p.setPen(QColor(C["text"])); f.setPointSize(9); f.setBold(True); p.setFont(f)
                p.drawText(QRectF(x, y + bh - 20, bw, 16), Qt.AlignCenter, f"hit rate {rate*100:.1f}%")
        if self.pkt is not None:                                   # request marker travelling above the boxes
            cx = x0 + self.pkt * (bw + gap) + bw / 2
            p.setPen(QPen(QColor(C["text"]), 1)); p.setBrush(QColor(self.pcol)); p.drawEllipse(QPointF(cx, y - 10), 6, 6)


class ChartBase(QWidget):
    """Charts grow in smoothly whenever new data arrives."""
    def __init__(self):
        super().__init__(); self.prog = 1.0
        self._an = QVariantAnimation(self); self._an.setDuration(650); self._an.setEasingCurve(QEasingCurve.OutCubic)
        self._an.valueChanged.connect(self._step)

    def _step(self, v):
        self.prog = float(v); self.update()

    def kick(self):
        self.prog = 1.0; self.update()


class BarChart(ChartBase):
    def __init__(self, title, percent=True):
        super().__init__(); self.title, self.percent = title, percent
        self.data = []; self.setMinimumHeight(210)

    def set_data(self, data):                                      # [(label, value, color)]
        self.data = data; self.kick()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height(); L, R, T, B = 44, 14, 38, 30
        p.setPen(QColor(C["text"])); f = QFont(self.font()); f.setBold(True); f.setPointSize(11); p.setFont(f)
        p.drawText(16, 24, self.title)
        f.setBold(False); f.setPointSize(9); p.setFont(f)
        vmax = 100.0 if self.percent else max([d[1] for d in self.data] + [1]) * 1.15
        for k in range(5):                                         # grid
            yy = T + (h - T - B) * (1 - k / 4)
            p.setPen(QPen(QColor(C["line"]), 1, Qt.DotLine)); p.drawLine(L, int(yy), w - R, int(yy))
            p.setPen(QColor(C["mute"])); val = vmax * k / 4
            p.drawText(QRectF(0, yy - 8, L - 6, 16), Qt.AlignRight | Qt.AlignVCenter, f"{val:.0f}" + ("%" if self.percent else ""))
        if not self.data: return
        slot = (w - L - R) / len(self.data); bw = min(70, slot * 0.55)
        for i, (lab, val, col) in enumerate(self.data):
            x = L + slot * i + (slot - bw) / 2; bh = (h - T - B) * min(val, vmax) / vmax * self.prog
            r = QRectF(x, h - B - bh, bw, bh)
            p.setPen(Qt.NoPen); p.setBrush(QColor(col)); p.drawRect(r)
            p.setPen(QColor(C["text"])); p.drawText(QRectF(x - 20, r.y() - 18, bw + 40, 16), Qt.AlignCenter, (f"{val:.1f}%" if self.percent else f"{val:,.0f}"))
            p.setPen(QColor(C["mute"])); p.drawText(QRectF(x - 20, h - B + 6, bw + 40, 16), Qt.AlignCenter, lab)


class LineChart(ChartBase):
    def __init__(self, title, xlabel="", ylabel=""):
        super().__init__(); self.title, self.xl, self.yl = title, xlabel, ylabel
        self.series, self.xticks, self.zero = [], None, True; self.setMinimumHeight(210)

    def set_data(self, series, xticks=None, zero=True):            # series: [(name,color,xs,ys)]
        self.series, self.xticks, self.zero = series, xticks, zero; self.kick()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height(); L, R, T, B = 52, 18, 38, 40
        f = QFont(self.font()); f.setBold(True); f.setPointSize(11); p.setFont(f); p.setPen(QColor(C["text"]))
        p.drawText(16, 24, self.title); f.setBold(False); f.setPointSize(9); p.setFont(f)
        allx = [x for s in self.series for x in s[2]]; ally = [y for s in self.series for y in s[3]]
        if not allx: return
        x0, x1 = min(allx), max(allx)
        if self.zero: y0, y1 = 0, max(ally) * 1.12 or 1
        else:
            lo, hi = min(ally), max(ally); pad = (hi - lo) * 0.25 or 1; y0, y1 = max(0, lo - pad), hi + pad
        if x1 == x0: x1 = x0 + 1
        px = lambda x: L + (w - L - R) * (x - x0) / (x1 - x0)
        py = lambda y: h - B - (h - T - B) * (y - y0) / (y1 - y0)
        for k in range(5):
            yv = y0 + (y1 - y0) * k / 4; yy = py(yv); p.setPen(QPen(QColor(C["line"]), 1, Qt.DotLine)); p.drawLine(L, int(yy), w - R, int(yy))
            p.setPen(QColor(C["mute"])); p.drawText(QRectF(0, yy - 8, L - 6, 16), Qt.AlignRight | Qt.AlignVCenter, f"{yv:.1f}")
        ticks = self.xticks or [(x0 + (x1 - x0) * k / 4, f"{x0 + (x1 - x0) * k / 4:.0f}") for k in range(5)]
        for xv, lab in ticks:
            p.setPen(QColor(C["mute"])); p.drawText(QRectF(px(xv) - 30, h - B + 6, 60, 16), Qt.AlignCenter, lab)
        p.drawText(QRectF(L, h - 18, w - L - R, 16), Qt.AlignCenter, self.xl)
        p.save(); p.setClipRect(QRectF(0, 0, L + (w - L) * self.prog, h))
        for si, (name, col, xs, ys) in enumerate(self.series):
            path = QPainterPath()
            for i, (x, y) in enumerate(zip(xs, ys)):
                (path.moveTo if i == 0 else path.lineTo)(px(x), py(y))
            fill = QPainterPath(path); fill.lineTo(px(xs[-1]), py(0)); fill.lineTo(px(xs[0]), py(0)); fill.closeSubpath()
            g = QLinearGradient(0, T, 0, h - B); c = QColor(col); c.setAlpha(70); g.setColorAt(0, c); c.setAlpha(0); g.setColorAt(1, c)
            p.setPen(QPen(QColor(col), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)); p.setBrush(Qt.NoBrush); p.drawPath(path)
            if len(xs) <= 12:
                p.setBrush(QColor(col)); p.setPen(QPen(QColor(C["bg"]), 2))
                for x, y in zip(xs, ys): p.drawEllipse(QPointF(px(x), py(y)), 5, 5)
            lx = w - R - 110; ly = T + 4 + si * 16                    # legend
            p.setPen(Qt.NoPen); p.setBrush(QColor(col)); p.drawRoundedRect(QRectF(lx, ly, 14, 6), 3, 3)
            p.setPen(QColor(C["mute"])); p.drawText(lx + 20, ly + 8, name)
        p.restore()


class TraceModel(QAbstractTableModel):
    HEAD = ["#", "Op", "Address", "L1 Set", "L1 Tag", "Served by", "Cycles"]
    def __init__(self):
        super().__init__(); self.rows, self.names, self.l1 = [], [], None
    def load(self, rows, names, l1):
        self.beginResetModel(); self.rows, self.names, self.l1 = rows, names, l1; self.endResetModel()
    def rowCount(self, _=None): return len(self.rows)
    def columnCount(self, _=None): return len(self.HEAD)
    def headerData(self, s, o, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and o == Qt.Horizontal: return self.HEAD[s]
    def data(self, idx, role=Qt.DisplayRole):
        i, addr, served, cyc, wr = self.rows[idx.row()]; c = idx.column()
        if role == Qt.DisplayRole:
            if c == 0: return i + 1
            if c == 1: return "W" if wr else "R"
            if c == 2: return f"0x{addr:08X}"
            if c in (3, 4):
                if not self.l1: return "-"
                st, t = self.l1.split(addr); return st if c == 3 else f"0x{t:X}"
            if c == 5: return (self.names[served] + " HIT") if served < len(self.names) else "MEMORY"
            return cyc
        if role == Qt.ForegroundRole:
            if c == 5: return QColor(C["red"] if served >= len(self.names) else (C["green"] if served == 0 else C["amber"]))
            if c == 1: return QColor(C["amber"] if wr else C["cyan"])
        if role == Qt.TextAlignmentRole and c != 2: return Qt.AlignCenter


class LevelConfig(QGroupBox):
    def __init__(self, name, size, block, assoc, lat, color, enabled=True):
        super().__init__(name); self.name, self.color = name, color
        self.setCheckable(True); self.setChecked(enabled)
        f = QFormLayout(self); f.setHorizontalSpacing(12); f.setVerticalSpacing(6)
        self.size = QSpinBox(); self.size.setRange(1, 65536); self.size.setValue(size); self.size.setSuffix(" KB")
        self.block = QComboBox(); self.block.addItems(["16", "32", "64", "128"]); self.block.setCurrentText(str(block))
        self.assoc = QSpinBox(); self.assoc.setRange(1, 64); self.assoc.setValue(assoc); self.assoc.setSuffix("-way")
        self.lat = QSpinBox(); self.lat.setRange(1, 1000); self.lat.setValue(lat); self.lat.setSuffix(" cycles")
        self.pol = QComboBox(); self.pol.addItems(["LRU", "FIFO", "Random"])
        for lab, wd in (("Capacity", self.size), ("Block (B)", self.block), ("Associativity", self.assoc), ("Latency", self.lat), ("Replacement", self.pol)):
            f.addRow(lab, wd)

    def cfg(self):
        return dict(name=self.name, size=self.size.value(), block=int(self.block.currentText()), assoc=self.assoc.value(),
                    lat=self.lat.value(), pol=self.pol.currentText())


def build(cfgs, mem, wb=True, wa=True):
    return Hierarchy([CacheLevel(c["name"], c["size"], c["block"], c["assoc"], c["lat"], c["pol"]) for c in cfgs], mem, wb, wa)


def nodes_for(h):
    nodes = [("CPU", "load / store\nrequests", None, C["text"])]
    for i, l in enumerate(h.levels):
        nodes.append((l.name, f"{fmt_size(l.size)} · {l.assoc}-way\n{l.block}B · {l.latency} cyc · {l.policy}", l.hit_rate, LEVEL_COLORS[i % 3]))
    nodes.append(("RAM", f"main memory\n{h.mem_latency} cycles", None, C["red"]))
    return nodes


def fill_cache_table(tbl, l, color, mark=None, limit=256):
    rows = min(l.num_sets, limit); tbl.clear(); tbl.setRowCount(rows); tbl.setColumnCount(l.assoc)
    tbl.setHorizontalHeaderLabels([f"Way {i}" for i in range(l.assoc)]); tbl.setVerticalHeaderLabels([f"Set {i}" for i in range(rows)])
    for r in range(rows):
        for w in range(l.assoc):
            it = QTableWidgetItem(""); it.setTextAlignment(Qt.AlignCenter); tbl.setItem(r, w, it)
        for w, (tag, dirty) in enumerate(l.sets[r].items()):
            it = tbl.item(r, w); it.setText(f"0x{l.base(r, tag):X}" + (" (D)" if dirty else "")); it.setForeground(QColor(C["amber"] if dirty else color))
        if mark == r:
            _m = QColor(C['accent']); _m.setAlpha(55)
            for w in range(l.assoc): tbl.item(r, w).setBackground(_m)
    tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    if mark is not None and mark < rows: tbl.scrollToItem(tbl.item(mark, 0))


def fmt_size(b): return f"{b//1024} KB" if b < 1 << 20 else f"{b/(1<<20):g} MB"



class BitsWidget(QWidget):
    """Shows the address in binary, coloured into TAG | INDEX | OFFSET fields."""
    def __init__(self):
        super().__init__(); self.setFixedHeight(96); self.info = None
    def set_info(self, addr, block, nsets, idx, tag):
        self.info = (addr, block, nsets, idx, tag); self.update()
    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font()); f.setPointSize(9); f.setBold(True); p.setFont(f); p.setPen(QColor(C["mute"]))
        p.drawText(2, 14, "ADDRESS BREAKDOWN  (L1 view)")
        if not self.info: return
        addr, block, nsets, idx, tag = self.info
        ob = block.bit_length() - 1; ib = (nsets - 1).bit_length(); nb = max(16, ((addr.bit_length() + 3) // 4) * 4, ob + ib + 1)
        cw = min(28, (self.width() - 10) / nb); y = 24; cols = [C["amber"], C["accent"], C["cyan"]]
        for k in range(nb):
            bit = nb - 1 - k; x = 5 + k * cw; kind = 0 if bit < ob else (1 if bit < ob + ib else 2)
            col = QColor(cols[kind]); bg = QColor(col); bg.setAlpha(50)
            p.setPen(Qt.NoPen); p.setBrush(bg); p.drawRoundedRect(QRectF(x + 1, y, cw - 2, 30), 5, 5)
            p.setPen(col); p.drawText(QRectF(x, y, cw, 30), Qt.AlignCenter, str((addr >> bit) & 1))
        for name, hi, lo, kind, val in (("TAG", nb - 1, ob + ib, 2, f"0x{tag:X}"), ("INDEX (set)", ob + ib - 1, ob, 1, str(idx)), ("OFFSET", ob - 1, 0, 0, str(addr % block))):
            if hi < lo: continue
            xa = 5 + (nb - 1 - hi) * cw; xb = 5 + (nb - lo) * cw; col = QColor(cols[kind])
            p.setPen(QPen(col, 2)); p.drawLine(QPointF(xa + 2, y + 38), QPointF(xb - 2, y + 38))
            p.setPen(col); p.drawText(QRectF(xa - 20, y + 42, xb - xa + 40, 18), Qt.AlignCenter, f"{name} = {val}")


TCOL = {"head": C["cyan"], "hit": C["green"], "miss": C["red"], "info": C["mute"], "fill": C["accent"], "evict": C["amber"], "note": C["text"]}


def set_theme(name):
    C.update(THEMES[name]["c"]); LEVEL_COLORS[:] = THEMES[name]["lv"]
    TCOL.update({"head": C["cyan"], "hit": C["green"], "miss": C["red"], "info": C["mute"], "fill": C["accent"], "evict": C["amber"], "note": C["text"]})


def to_html(lines):
    out = []
    for k, t in lines:
        st = f"color:{TCOL[k]};margin:5px 0;" + ("font-size:14px;font-weight:bold;" if k == "head" else "")
        out.append(f"<p style='{st}'>{t}</p>")
    return "".join(out)


class TourTab(QWidget):
    """Guided tour / step debugger: walk any scenario (or your own workload) one access at a time."""
    def __init__(self, main):
        super().__init__(); self.main = main; self.ops, self.pos, self.h, self.cfg, self.intro = [], 0, None, None, ""
        self.auto = QTimer(self); self.auto.timeout.connect(self.next)
        root = QHBoxLayout(self); root.setContentsMargins(16, 16, 16, 16); root.setSpacing(16)
        left = QVBoxLayout(); cap = QLabel("Scenarios"); cap.setStyleSheet("font-weight:bold;")
        self.lst = QListWidget(); self.lst.setFixedWidth(270)
        for sc in SCENARIOS: self.lst.addItem(sc["name"])
        self.lst.addItem("My workload (first 300)")
        for k in range(self.lst.count()): self.lst.item(k).setSizeHint(QSize(0, 30))
        self.desc = QLabel(); self.desc.setWordWrap(True); self.desc.setStyleSheet(f"color:{C['mute']};")
        self.cfgline = QLabel(); self.cfgline.setWordWrap(True); self.cfgline.setStyleSheet(f"color:{C['cyan']};font-size:11px;")
        left.addWidget(cap); left.addWidget(self.lst, 1); left.addWidget(self.cfgline); root.addLayout(left)
        right = QVBoxLayout(); right.setSpacing(10)
        self.diagram = HierarchyDiagram(); self.bits = BitsWidget()
        ctl = QHBoxLayout(); self.b_reset = QPushButton("Restart"); self.b_back = QPushButton("Back"); self.b_next = QPushButton("Next")
        self.b_next.setObjectName("primary"); self.b_auto = QPushButton("Auto-play")
        for b, fn in ((self.b_reset, lambda: self.rebuild(0)), (self.b_back, lambda: self.rebuild(max(0, self.pos - 1))), (self.b_next, self.next), (self.b_auto, self.toggle_auto)):
            b.clicked.connect(fn); ctl.addWidget(b)
        self.step_lbl = QLabel(""); self.step_lbl.setStyleSheet(f"color:{C['mute']};font-weight:600;"); ctl.addWidget(self.step_lbl)
        self.prog = QProgressBar(); self.prog.setTextVisible(False)
        self.text = QTextBrowser(); self.lvl = QComboBox(); self.tbl = QTableWidget(); self.tbl.setAlternatingRowColors(True)
        self.lvl.currentIndexChanged.connect(self.fill_table)
        rb = QVBoxLayout(); hh = QHBoxLayout(); hh.addWidget(QLabel("Cache contents:")); hh.addWidget(self.lvl, 1); rb.addLayout(hh); rb.addWidget(self.tbl)
        bot = QHBoxLayout(); bot.setSpacing(12); bot.addWidget(self.text, 5); bot.addLayout(rb, 4)
        for w in (self.diagram, self.bits): right.addWidget(w)
        right.addLayout(ctl); right.addWidget(self.prog); right.addWidget(self.desc); right.addLayout(bot, 1); root.addLayout(right, 1)
        self.lst.currentRowChanged.connect(self.load); self.lst.setCurrentRow(0)

    def load(self, row):
        self.auto.stop(); self.b_auto.setText("Auto-play"); m = self.main
        if 0 <= row < len(SCENARIOS):
            sc = SCENARIOS[row]; self.cfg = dict(cfgs=TEACH["cfgs"], mem=TEACH["mem"], wb=sc.get("wb", True), wa=True)
            self.ops = parse_ops(sc["ops"]); self.intro = sc["desc"]
        else:
            if not getattr(m, "ops", None): return
            wb, wa = m.wflags(); self.cfg = dict(cfgs=m.cfgs(), mem=m.mem.value(), wb=wb, wa=wa); self.ops = list(m.ops[:300])
            self.intro = "Replays the first 300 accesses of the workload and cache settings from the sidebar. Press Next to follow every request."
        c = self.cfg; self.cfgline.setText(" · ".join(f"{x['name']} {fmt_size(x['size']*1024)}/{x['assoc']}-way/{x['lat']}c" for x in c["cfgs"]) + f" · RAM {c['mem']}c · " + ("write-back" if c["wb"] else "write-through"))
        self.desc.setText(self.intro); self.lvl.blockSignals(True); self.lvl.clear(); self.lvl.addItems([x["name"] for x in c["cfgs"]]); self.lvl.blockSignals(False)
        self.rebuild(0)

    def rebuild(self, upto):
        c = self.cfg; self.h = build(c["cfgs"], c["mem"], c["wb"], c["wa"]); self.pos = 0
        for op in self.ops[:upto]: self.h.access(*op); self.pos += 1
        self.show_step(False)

    def next(self):
        if self.pos >= len(self.ops): self.auto.stop(); self.b_auto.setText("Auto-play"); return
        self.h.access(*self.ops[self.pos]); self.pos += 1; self.show_step(True)

    def toggle_auto(self):
        if self.auto.isActive(): self.auto.stop(); self.b_auto.setText("Auto-play")
        else:
            if self.pos >= len(self.ops): self.rebuild(0)
            self.auto.start(1300); self.b_auto.setText("Pause")

    def show_step(self, animate):
        h, n = self.h, len(self.ops); self.diagram.set_nodes(nodes_for(h))
        self.step_lbl.setText(f"  step {self.pos} / {n}"); self.prog.setValue(int(100 * self.pos / max(1, n)))
        if self.pos == 0:
            html = to_html([("head", "Ready"), ("info", self.intro), ("note", "Press <b>Next</b> to send the first request down the hierarchy.")])
            self.bits.info = None; self.bits.update()
        else:
            last = h.last; html = to_html(explain(h, last)); self.diagram.highlight(last["served"] + 1, animate, last["write"])
            l0 = h.levels[0]; idx, tag = l0.split(last["addr"]); self.bits.set_info(last["addr"], l0.block, l0.num_sets, idx, tag)
        if self.pos == n:
            html += to_html([("head", "Scenario complete"), ("note", f"{n} accesses · average access time <b>{h.total_cycles / n:.2f} cycles</b> · L1 hit rate <b>{h.levels[0].hit_rate*100:.0f}%</b>"
                               f" · L1 misses: {h.miss3[0]} cold, {h.miss3[1]} capacity, {h.miss3[2]} conflict · write-backs: {sum(h.writebacks)} · memory writes: {h.mem_writes}")])
        self.text.setHtml(html); self.fill_table()

    def fill_table(self):
        if not self.h or self.lvl.currentIndex() < 0: return
        k = self.lvl.currentIndex(); l = self.h.levels[k]; mark = None
        if self.pos and self.h.last:
            for name, idx, _, _ in self.h.last["steps"]:
                if name == l.name: mark = idx
        fill_cache_table(self.tbl, l, LEVEL_COLORS[k % 3], mark)


# ----------------------------------------------------------------------------- main window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Multi-Level Cache Hierarchy Simulator"); self.resize(1480, 900)
        root = QWidget(); root.setObjectName("root"); self.setCentralWidget(root)
        lay = QHBoxLayout(root); lay.setContentsMargins(16, 16, 16, 16); lay.setSpacing(16)
        self.hier = None; self.addrs = []; self.trace = []; self.play_i = 0
        self.timer = QTimer(self); self.timer.timeout.connect(self.tick)
        lay.addWidget(self.build_sidebar()); lay.addWidget(self.build_main(), 1)
        self.make_menu()
        self.run()

    def make_menu(self):
        mb = self.menuBar(); f = mb.addMenu("&File")
        a = f.addAction("&Export trace as CSV..."); a.triggered.connect(self.export); f.addSeparator()
        f.addAction("E&xit").triggered.connect(self.close)
        m = mb.addMenu("&Simulation"); a = m.addAction("&Run"); a.setShortcut("F5"); a.triggered.connect(self.run)
        m.addAction("R&eplay").triggered.connect(self.toggle_play); m.addAction("Parameter &sweep").triggered.connect(self.sweep)
        tm = mb.addMenu("&View").addMenu("&Colour theme")
        for name in THEMES: tm.addAction(name).triggered.connect(lambda _=False, n=name: self.switch_theme(n))
        mb.addMenu("&Help").addAction("&About").triggered.connect(self.about)

    def switch_theme(self, name):
        set_theme(name); app = QApplication.instance(); app.setStyleSheet(make_qss())
        w = MainWindow(); w.resize(self.size()); w.move(self.pos()); w.show(); app._win = w; self.close()

    def about(self):
        QMessageBox.about(self, "About", "Multi-Level Cache Hierarchy Simulator\n\nModels L1/L2/L3 lookup, access latency and fallback to main memory.\nPython 3 + PySide6.")

    # ---- sidebar
    def build_sidebar(self):
        box = QWidget(); v = QVBoxLayout(box); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(10)
        v.addWidget(QLabel("<b>Settings</b>"))
        inner = QWidget(); iv = QVBoxLayout(inner); iv.setContentsMargins(0, 0, 8, 0); iv.setSpacing(6)
        self.levels = [LevelConfig("L1", 32, 64, 8, 4, C["cyan"]), LevelConfig("L2", 256, 64, 8, 12, C["accent"]),
                       LevelConfig("L3", 2048, 64, 16, 40, C["pink"])]
        for l in self.levels: iv.addWidget(l)
        mg = QGroupBox("Main Memory"); mf = QFormLayout(mg)
        self.mem = QSpinBox(); self.mem.setRange(1, 5000); self.mem.setValue(200); self.mem.setSuffix(" cycles"); mf.addRow("Latency", self.mem)
        iv.addWidget(mg)
        pg = QGroupBox("Write Policy"); pf = QFormLayout(pg)
        self.wb = QComboBox(); self.wb.addItems(["Write-back", "Write-through"])
        self.wa = QComboBox(); self.wa.addItems(["Write-allocate", "No-write-allocate"])
        self.wpct = QSpinBox(); self.wpct.setRange(0, 100); self.wpct.setValue(25); self.wpct.setSuffix(" % writes")
        for lab, wd in (("On write hit", self.wb), ("On write miss", self.wa), ("Write mix", self.wpct)): pf.addRow(lab, wd)
        iv.addWidget(pg)
        wg = QGroupBox("Workload"); wf = QFormLayout(wg)
        self.kind = QComboBox(); self.kind.addItems(WORKLOADS); self.kind.setCurrentText("Hotspot (80/20)")
        self.n = QSpinBox(); self.n.setRange(10, 500000); self.n.setValue(20000); self.n.setSingleStep(5000)
        self.space = QSpinBox(); self.space.setRange(1, 1 << 20); self.space.setValue(1024); self.space.setSuffix(" KB")
        self.stride = QSpinBox(); self.stride.setRange(4, 8192); self.stride.setValue(64); self.stride.setSuffix(" B")
        self.ws = QSpinBox(); self.ws.setRange(1, 1 << 20); self.ws.setValue(64); self.ws.setSuffix(" KB")
        self.seed = QSpinBox(); self.seed.setRange(0, 99999); self.seed.setValue(42)
        self.custom = QPlainTextEdit(); self.custom.setPlaceholderText("Addresses (dec or 0x hex). Prefix R: or W: for reads/writes, e.g.  W:0x40 R:128 0x80"); self.custom.setFixedHeight(70)
        for lab, wd in (("Pattern", self.kind), ("Accesses", self.n), ("Address space", self.space), ("Stride", self.stride),
                        ("Working set", self.ws), ("Seed", self.seed)): wf.addRow(lab, wd)
        wf.addRow(self.custom); iv.addWidget(wg); iv.addStretch()
        sc = QScrollArea(); sc.setWidget(inner); sc.setWidgetResizable(True); sc.setFixedWidth(330)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff); v.addWidget(sc, 1)
        run = QPushButton("Run simulation"); run.setObjectName("primary"); run.clicked.connect(self.run); shadow(run, 24)
        row = QHBoxLayout(); self.play = QPushButton("Replay"); self.play.clicked.connect(self.toggle_play)
        exp = QPushButton("Export CSV..."); exp.clicked.connect(self.export); row.addWidget(self.play); row.addWidget(exp)
        v.addWidget(run); v.addLayout(row); box.setFixedWidth(330)
        return box

    # ---- main area
    def build_main(self):
        tabs = QTabWidget(); self.tabs = tabs
        # dashboard
        dash = QWidget(); dv = QVBoxLayout(dash); dv.setContentsMargins(16, 16, 16, 16); dv.setSpacing(14)
        self.diagram = HierarchyDiagram(); dv.addWidget(self.diagram)
        self.live = QLabel(""); self.live.setAlignment(Qt.AlignCenter); self.live.setStyleSheet(f"color:{C['mute']};")
        self.prog = QProgressBar(); self.prog.setTextVisible(False); self.prog.setFixedHeight(8)
        dv.addWidget(self.live); dv.addWidget(self.prog)
        kr = QHBoxLayout(); kr.setSpacing(12)
        self.k_amat, self.k_cyc, self.k_hit, self.k_mem, self.k_spd = (Kpi("Avg access time", C["cyan"]), Kpi("Total cycles", C["accent"]),
            Kpi("Cache hit rate", C["green"]), Kpi("Memory accesses", C["red"]), Kpi("Speedup vs no cache", C["amber"]))
        for k in (self.k_amat, self.k_cyc, self.k_hit, self.k_mem, self.k_spd): kr.addWidget(k)
        dv.addLayout(kr)
        cr = QHBoxLayout(); cr.setSpacing(12)
        self.ch_hit = BarChart("Hit rate per level"); self.ch_serv = BarChart("Where requests were served")
        self.ch_3c = BarChart("L1 misses by cause (3C)", percent=False)
        self.ch_amat = LineChart("Running average access time", "accesses", "cycles")
        for c in (self.ch_hit, self.ch_serv, self.ch_3c, self.ch_amat): cr.addWidget(c, 1)
        dv.addLayout(cr)
        tabs.addTab(dash, "Dashboard")
        self.tour = TourTab(self); tabs.addTab(self.tour, "Step-by-Step")
        # trace
        self.tmodel = TraceModel(); tv = QTableView(); tv.setModel(self.tmodel); tv.setAlternatingRowColors(True)
        tv.verticalHeader().hide(); tv.setShowGrid(False); tv.setSelectionBehavior(QAbstractItemView.SelectRows)
        tv.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch); tv.verticalHeader().setDefaultSectionSize(28)
        tabs.addTab(tv, "Access Trace")
        # contents
        cw = QWidget(); cv = QVBoxLayout(cw); cv.setContentsMargins(14, 14, 14, 14)
        top = QHBoxLayout(); top.addWidget(QLabel("Inspect cache:")); self.view_sel = QComboBox(); self.view_sel.currentIndexChanged.connect(self.fill_contents)
        top.addWidget(self.view_sel); self.view_info = QLabel(""); self.view_info.setStyleSheet(f"color:{C['mute']};"); top.addWidget(self.view_info, 1)
        cv.addLayout(top); self.ctable = QTableWidget(); self.ctable.setAlternatingRowColors(True); cv.addWidget(self.ctable)
        tabs.addTab(cw, "Cache Contents")
        # analysis
        aw = QWidget(); av = QVBoxLayout(aw); av.setContentsMargins(16, 16, 16, 16)
        b = QPushButton("Run parameter sweep"); b.clicked.connect(self.sweep); av.addWidget(b)
        self.sw1 = LineChart("L1 capacity vs. average access time", "L1 size", "cycles"); self.sw2 = LineChart("L1 associativity vs. average access time", "ways", "cycles")
        self.sw3 = LineChart("Block size (all levels) vs. average access time", "block bytes", "cycles")
        for c in (self.sw1, self.sw2, self.sw3): c.zero = False
        av.addWidget(self.sw1); av.addWidget(self.sw2); av.addWidget(self.sw3)
        self.note = QLabel("Sweeps re-run the same address stream while varying only L1 (other levels as configured)."); self.note.setStyleSheet(f"color:{C['mute']};"); av.addWidget(self.note)
        tabs.addTab(aw, "Analysis")
        # report
        self.report = QPlainTextEdit(); self.report.setReadOnly(True); self.report.setFont(QFont("Consolas", 10))
        tabs.addTab(self.report, "Report")
        return tabs

    # ---- logic
    def cfgs(self):
        return [l.cfg() for l in self.levels if l.isChecked()]

    def wflags(self):
        return self.wb.currentIndex() == 0, self.wa.currentIndex() == 0

    def run(self):
        self.timer.stop(); self.play.setText("Replay")
        cfgs = self.cfgs()
        if not cfgs:
            QMessageBox.warning(self, "No cache", "Enable at least one cache level."); return
        self.ops = make_ops(self.kind.currentText(), self.n.value(), self.space.value(), self.stride.value(),
                            self.ws.value(), self.seed.value(), self.custom.toPlainText(), self.wpct.value())
        self.addrs = [a for a, _ in self.ops]
        if not self.addrs:
            QMessageBox.warning(self, "No addresses", "The workload produced no addresses."); return
        self.hier = h = build(cfgs, self.mem.value(), *self.wflags()); self.trace = []; xs, ys = [], []
        step = max(1, len(self.addrs) // 300)
        for i, (a, wr) in enumerate(self.ops):
            s, c = h.access(a, wr); self.trace.append((i, a, s, c, wr))
            if i % step == 0 or i == len(self.addrs) - 1: xs.append(i + 1); ys.append(h.total_cycles / (i + 1))
        self.update_all(xs, ys)

    def update_all(self, xs, ys):
        h, N = self.hier, len(self.addrs); names = [l.name for l in h.levels]
        self.refresh_diagram(final=True)
        amat = h.total_cycles / N; hits = N - h.mem_accesses
        self.k_amat.set(lambda v: f"{v:.2f}", amat, f"formula: {h.amat_formula():.2f} cycles")
        self.k_cyc.set(lambda v: f"{v:,.0f}", h.total_cycles, f"{N:,} accesses ({h.writes:,} writes)")
        self.k_hit.set(lambda v: f"{v:.1f}%", hits / N * 100, f"{hits:,} served by caches")
        self.k_mem.set(lambda v: f"{v:,.0f}", h.mem_accesses, f"{h.mem_accesses/N*100:.1f}% of accesses · {h.mem_writes:,} mem writes")
        self.k_spd.set(lambda v: f"{v:.2f}×", (N * h.mem_latency) / h.total_cycles, f"vs {h.mem_latency} cycles every access")
        self.ch_hit.set_data([(l.name, l.hit_rate * 100, LEVEL_COLORS[i % 3]) for i, l in enumerate(h.levels)])
        served = [0] * (len(names) + 1)
        for _, _, s, _, _ in self.trace: served[s] += 1
        self.ch_serv.set_data([(n, served[i] / N * 100, LEVEL_COLORS[i % 3]) for i, n in enumerate(names)] + [("RAM", served[-1] / N * 100, C["red"])])
        self.ch_amat.set_data([("avg cycles", C["cyan"], xs, ys)])
        self.ch_3c.set_data([("Cold", h.miss3[0], C["amber"]), ("Capacity", h.miss3[1], C["pink"]), ("Conflict", h.miss3[2], C["red"])])
        self.tmodel.load(self.trace[:5000], names, h.levels[0])
        self.view_sel.blockSignals(True); self.view_sel.clear(); self.view_sel.addItems(names); self.view_sel.blockSignals(False); self.fill_contents()
        self.live.setText(f"Simulation complete · {N:,} accesses · {self.kind.currentText()}"); self.prog.setValue(100)
        self.write_report(amat)
        self.statusBar().showMessage(f"{N:,} accesses, average access time {amat:.2f} cycles, cache hit rate {hits/N*100:.1f}%")

    def refresh_diagram(self, final=False, counts=None):
        h = self.hier; nodes = [("CPU", "load / store\nrequests", None, C["text"])]
        for i, l in enumerate(h.levels):
            sub = f"{fmt_size(l.size)} · {l.assoc}-way\n{l.block}B · {l.latency} cyc · {l.policy}"
            nodes.append((l.name, sub, l.hit_rate if final else (counts[i][0] / counts[i][1] if counts and counts[i][1] else 0), LEVEL_COLORS[i % 3]))
        nodes.append(("RAM", f"main memory\n{h.mem_latency} cycles", None, C["red"]))
        self.diagram.set_nodes(nodes)

    def fill_contents(self):
        if not self.hier or self.view_sel.currentIndex() < 0: return
        k = self.view_sel.currentIndex(); l = self.hier.levels[k]; fill_cache_table(self.ctable, l, LEVEL_COLORS[k % 3])
        filled = sum(len(x) for x in l.sets); dirty = sum(1 for x in l.sets for d in x.values() if d)
        self.view_info.setText(f"  {l.num_sets} sets × {l.assoc} ways · {filled}/{l.num_sets*l.assoc} lines valid · {dirty} dirty (D) · {l.evictions:,} evictions"
                               + (f" · showing first 256 sets" if l.num_sets > 256 else "") + " · cells show block base address")

    def write_report(self, amat):
        h, N = self.hier, len(self.addrs)
        t = ["MULTI-LEVEL CACHE HIERARCHY SIMULATION REPORT", "=" * 62, f"Workload      : {self.kind.currentText()}", f"Accesses      : {N:,}", ""]
        t.append(f"{'Level':<6}{'Size':>9}{'Ways':>6}{'Block':>7}{'Lat':>6}{'Hits':>11}{'Misses':>11}{'Hit%':>8}{'Evict':>9}")
        for l in h.levels:
            t.append(f"{l.name:<6}{fmt_size(l.size):>9}{l.assoc:>6}{l.block:>7}{l.latency:>6}{l.hits:>11,}{l.misses:>11,}{l.hit_rate*100:>8.2f}{l.evictions:>9,}")
        t += [f"{'RAM':<6}{'':>9}{'':>6}{'':>7}{h.mem_latency:>6}{h.mem_accesses:>11,}", "",
              f"Total cycles            : {h.total_cycles:,}", f"Measured AMAT           : {amat:.4f} cycles",
              f"Analytical AMAT         : {h.amat_formula():.4f} cycles  (t1 + m1(t2 + m2(t3 + m3·tmem)))",
              f"No-cache baseline       : {h.mem_latency:.2f} cycles/access", f"Speedup                 : {h.mem_latency/amat:.2f}x",
              "", f"L1 miss causes (3C)    : {h.miss3[0]:,} compulsory · {h.miss3[1]:,} capacity · {h.miss3[2]:,} conflict",
              f"Reads / writes          : {h.reads:,} / {h.writes:,}   ({'write-back' if h.write_back else 'write-through'}, {'write-allocate' if h.write_allocate else 'no-write-allocate'})",
              f"Write-backs per level   : " + ", ".join(f"{l.name}={n:,}" for l, n in zip(h.levels, h.writebacks)) + f"   · memory writes: {h.mem_writes:,}",
              "", "Policy: lookup proceeds L1 -> L2 -> L3 -> RAM; on a hit at level k the block is filled into all levels above k.",
              "Write-backs/memory writes go through a write buffer and add no cycles to the critical path (model assumption)."]
        self.report.setPlainText("\n".join(t))

    # ---- animation
    def toggle_play(self):
        if not self.hier: return
        if self.timer.isActive(): self.timer.stop(); self.play.setText("Replay"); return
        self.sim = build(self.cfgs(), self.mem.value(), *self.wflags()); self.play_i = 0; self.pcount = [[0, 0] for _ in self.sim.levels]
        self.play_n = min(len(self.addrs), 3000); self.play_step = max(1, self.play_n // 250)
        self.timer.start(40); self.play.setText("Stop"); self.tabs.setCurrentIndex(0)

    def tick(self):
        for _ in range(self.play_step):
            if self.play_i >= self.play_n: self.timer.stop(); self.play.setText("Replay"); self.refresh_diagram(final=True); return
            s, c = self.sim.access(*self.ops[self.play_i]); self.play_i += 1
            for i in range(len(self.sim.levels)):
                if i <= s: self.pcount[i][1] += 1; self.pcount[i][0] += (i == s)
        self.refresh_diagram(counts=self.pcount); self.diagram.highlight(s + 1)
        where = self.sim.levels[s].name + " hit" if s < len(self.sim.levels) else "main memory"
        self.live.setText(f"Replaying access {self.play_i:,}/{self.play_n:,} · 0x{self.addrs[self.play_i-1]:08X} → {where} ({c} cycles)")
        self.prog.setValue(int(self.play_i / self.play_n * 100))

    # ---- analysis / export
    def sweep(self):
        cfgs = self.cfgs()
        if not self.addrs or cfgs[0]["name"] != "L1":
            QMessageBox.information(self, "Sweep", "Enable L1 and run a simulation first."); return
        def amat(cl):
            hh = build(cl, self.mem.value(), *self.wflags())
            for a, wr in self.ops: hh.access(a, wr)
            return hh.total_cycles / len(self.ops)
        sizes = [4, 8, 16, 32, 64, 128, 256]; ways = [1, 2, 4, 8, 16]; blocks = [16, 32, 64, 128]
        ys1 = [amat([{**cfgs[0], "size": z}] + cfgs[1:]) for z in sizes]
        ys2 = [amat([{**cfgs[0], "assoc": w}] + cfgs[1:]) for w in ways]
        ys3 = [amat([{**c, "block": b} for c in cfgs]) for b in blocks]
        for ch, ys, col, labs in ((self.sw1, ys1, C["cyan"], [f"{z}KB" for z in sizes]), (self.sw2, ys2, C["pink"], [f"{w}-way" for w in ways]), (self.sw3, ys3, C["amber"], [f"{b}B" for b in blocks])):
            ch.set_data([("AMAT", col, list(range(len(ys))), ys)], [(i, t) for i, t in enumerate(labs)], zero=False)
        self.note.setText(f"Best L1 size: {sizes[ys1.index(min(ys1))]} KB ({min(ys1):.2f} cycles) · best associativity: {ways[ys2.index(min(ys2))]}-way ({min(ys2):.2f}) · best block size: {blocks[ys3.index(min(ys3))]} B ({min(ys3):.2f})")

    def export(self):
        if not self.hier: return
        path, _ = QFileDialog.getSaveFileName(self, "Export trace", "cache_trace.csv", "CSV (*.csv)")
        if not path: return
        names = [l.name for l in self.hier.levels]
        with open(path, "w", newline="") as f:
            w = csv.writer(f); w.writerow(["index", "op", "address", "served_by", "cycles"])
            for i, a, s, c, wr in self.trace: w.writerow([i + 1, "W" if wr else "R", f"0x{a:08X}", names[s] if s < len(names) else "RAM", c])


if __name__ == "__main__":
    app = QApplication(sys.argv); app.setStyle("Fusion"); app.setStyleSheet(make_qss())
    win = MainWindow(); win.show()
    if "--shot" in sys.argv:
        def shot():
            win.grab().save("shot_dash.png"); win.tabs.setCurrentIndex(1); win.tour.lst.setCurrentRow(4)
            for _ in range(5): win.tour.next()
            QTimer.singleShot(1300, lambda: (win.grab().save("shot_tour.png"), win.tabs.setCurrentIndex(4), win.sweep(), QTimer.singleShot(900, lambda: (win.grab().save("shot_analysis.png"), app.quit()))))
        QTimer.singleShot(900, shot)
    sys.exit(app.exec())
