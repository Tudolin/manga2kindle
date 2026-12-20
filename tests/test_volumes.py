from manga2kindle.pipeline.compiler import split_evenly
from manga2kindle.pipeline.kcc import build_args
from manga2kindle.config import KccCfg
from manga2kindle.pipeline.volumes import dedupe, group_into_volumes, parse_volume
from manga2kindle.suwayomi.client import Chapter


def ch(n, name="", scan=None, cid=None):
    return Chapter(id=cid or int(n * 10), name=name, number=n, scanlator=scan, source_order=0)


def test_parse_volume():
    assert parse_volume("Vol.3 Ch.25") == 3
    assert parse_volume("Volume 03 - Capítulo 25") == 3
    assert parse_volume("Capítulo 25") is None


def test_group_by_tags_and_completeness():
    chs = [ch(1, "Vol.1 Ch.1"), ch(2, "Vol.1 Ch.2"), ch(3, "Vol.2 Ch.3"), ch(4, "Vol.2 Ch.4")]
    vols = group_into_volumes(chs, "auto")
    assert [v.number for v in vols] == [1, 2]
    assert vols[0].complete and not vols[1].complete


def test_fallback_to_chunks_when_no_tags():
    chs = [ch(i, f"Capítulo {i}") for i in range(1, 24)]
    vols = group_into_volumes(chs, "auto", chunk_size=10)
    assert [len(v.chapters) for v in vols] == [10, 10, 3]
    assert [v.complete for v in vols] == [True, True, False]


def test_dedupe_prefers_scanlator():
    chs = [ch(1, scan="A", cid=1), ch(1, scan="B", cid=2), ch(2, scan="A", cid=3)]
    out = dedupe(chs, preferred_scanlator="B")
    assert [c.id for c in out] == [2, 3]


def test_split_evenly():
    assert split_evenly(list(range(10)), 3) == [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9]]


def test_kcc_args_webtoon_drops_splitter():
    args = build_args(KccCfg(), "X Vol. 01", "Autor", webtoon=True)
    assert "-w" in args and "-m" not in args
    assert not any(a.startswith("--splitter") for a in args)
    assert args[:4] == ["-p", "KPW6", "-f", "EPUB"]


# ---- mapa de volumes / MangaDex / layout / upscale ----
from manga2kindle.mangadex import parse_aggregate
from manga2kindle.pipeline.volumes import parse_ranges
from manga2kindle.pipeline.upscale import fit_scale
from manga2kindle.pipeline.layout import is_page_like
from manga2kindle.config import UpscaleCfg


def test_parse_ranges():
    assert parse_ranges("140-148") == [(140.0, 148.0)]
    assert parse_ranges("1, 2.5, 4-5") == [(1, 1), (2.5, 2.5), (4, 5)]


def test_manual_map_gachiakuta_like():
    chs = [ch(i, f"Capítulo {i}") for i in range(130, 160)]
    vols = group_into_volumes(chs, "auto", manual_map={16: "131-139", 17: "140-148"})
    by = {v.number: v for v in vols}
    assert by[17].chapter_range == "140–148" and by[17].complete
    assert by[16].complete
    assert by[18].chapter_range == "149–159" and not by[18].complete  # pendente
    # antes do mapa: agrupado por estimativa, sem perder capítulos
    assert by[15].source == "estimado" and 130 in [c.number for c in by[15].chapters]
    assert sum(len(v.chapters) for v in vols) == 30


def test_manual_map_incomplete_when_chapter_missing():
    chs = [ch(i) for i in range(140, 148)]  # falta o 148
    vols = group_into_volumes(chs, "auto", manual_map={17: "140-148"})
    assert not vols[0].complete


def test_mangadex_aggregate_parse_and_group():
    payload = {"volumes": {
        "1": {"volume": "1", "chapters": {"1": {}, "2": {}, "3": {}, "4": {}}},
        "2": {"volume": "2", "chapters": {"5": {}, "6": {}}},
        "none": {"volume": "none", "chapters": {"7": {}}}}}
    vmap = parse_aggregate(payload)
    assert vmap == {1: [1, 2, 3, 4], 2: [5, 6]}
    vols = group_into_volumes([ch(i, f"Cap {i}") for i in range(1, 8)], "auto", mangadex_map=vmap)
    assert [(v.number, len(v.chapters), v.complete) for v in vols] == [(1, 4, True), (2, 2, True), (3, 1, False)]


def test_map_starting_late_keeps_early_chapters():
    chs = [ch(i) for i in range(1, 31)]
    vols = group_into_volumes(chs, "auto", chunk_size=9, manual_map={4: "28-30"})
    assert [(v.number, v.chapter_range) for v in vols] == [(1, "1–9"), (2, "10–18"), (3, "19–27"), (4, "28–30")]


def test_layout_and_fit_scale():
    assert is_page_like(1000, 1500) and is_page_like(1800, 1300)
    assert not is_page_like(720, 3101) and not is_page_like(720, 150)
    cfg = UpscaleCfg()
    assert round(fit_scale(720, 3101, cfg, strip=True), 2) == 1.77
    assert fit_scale(1400, 2000, cfg, strip=False) < 1.15        # já em alta: não faz upscale
    assert fit_scale(800, 1150, cfg, strip=False) > 1.4          # página pequena: faz


def test_split_by_weight_balanced():
    from manga2kindle.pipeline.compiler import split_by_weight
    w = [10, 18, 17, 15, 16, 13, 17, 17, 15, 17]
    g = split_by_weight(list("abcdefghij"), w, 5)
    assert len(g) == 5 and sum(len(x) for x in g) == 10
    sums = [sum(w["abcdefghij".index(c)] for c in x) for x in g]
    assert max(sums) - min(sums) <= 18
    assert split_by_weight(list("ab"), [5, 5], 4) == [["a"], ["b"]]
    assert split_by_weight(list("abc"), [1, 1, 1], 1) == [["a", "b", "c"]]


def test_langs():
    from manga2kindle.server import langs as L
    assert L.chapter_lang("[vi] Mangatheoyeucau", "all") == "vi"
    assert L.chapter_lang("[pt-br] Scan", "all") == "pt-br"
    assert L.chapter_lang("Scan BR", "pt-BR") == "pt-br"
    assert L.chapter_lang("Scan", "all") is None
    assert L.from_source_name("Manga Online (PT-BR)") == "pt-br"
    assert L.from_source_name("MangaDex (ALL)") is None
    assert L.rank("pt-br", ["pt-br", "en"]) == 0
    assert L.rank("vi", ["pt-br", "en"]) == 50


def test_title_match_alt_and_near():
    from difflib import SequenceMatcher
    from manga2kindle.server.sources import _norm
    wanted = {_norm(x) for x in ["Oyasumi Punpun", "Boa noite Punpun!", "Monster"]}

    def m(name):
        n = _norm(name)
        return n in wanted or any(min(len(n), len(w)) >= 10 and SequenceMatcher(None, n, w).ratio() >= 0.9
                                  for w in wanted)
    assert m("Boa Noite, Punpun") and m("Oyasumi Punpun!") and m("Monster")
    assert not m("Re:Monster") and not m("Monsters")
