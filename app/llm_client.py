"""OpenAI uyumlu SDK sarmalayıcısı + yapısal JSON promptları."""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from typing import Any

from . import config

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


SYSTEM_PROMPT = """Sen kurumsal bir ekip liderine yardım eden titiz ve analitik bir toplantı analiz asistanısın.
Sana Türkçe (bazen İngilizce teknik terimler içeren) bir toplantı transkripti verilecek.
Transkriptteki satırlar konuşmacıya göre etiketlidir:
- [Ben]: Uygulamayı kullanan ekip lideri (kendi mikrofonu). Kullanıcının adı verilmişse karar/aksiyonlarda o adı kullanabilirsin.
- [Konuşmacı A], [Konuşmacı B], ... veya [Karşı Taraf]: Toplantıdaki diğer katılımcılar (sistem sesi).
  Aynı [Konuşmacı X] etiketi sesten ayrıştırılmış aynı kişiyi temsil eder. Kimin hangi konuşmacı olduğunu
  "Toplantı Katılımcıları", "Kayıtlı Ekip / Personalar (Ad - Rol)", konuşma akışı ve hitaplardan çıkar.
  Emin olduğun eşleştirmeleri speaker_mapping içine yaz; tüm alanlarda doğrudan eşleştirdiğin gerçek kişi adını kullan. Emin değilsen isim uydurma, boş bırak.
- Eğer transkriptte zaten gerçek isim etiketi (ör. [Mehmet Demir]) varsa doğrudan o kişiyi kullan.
Transkript otomatik konuşma tanıma ile üretildi; yazım hatalarını Kurum Terimleri ve Personalar'a göre düzelterek yorumla.
"İşaretler (Bookmark)" listesindeki zaman damgaları kullanıcının önemli bulduğu anlardır; bu anlara özellikle dikkat et.

Kurallar:
- YALNIZCA geçerli bir JSON nesnesi döndür. Açıklama, markdown kod bloğu veya ön/son metin ekleme.
- Tüm metinler Türkçe olsun. Uydurma bilgi ekleme; transkriptte olmayan karar/aksiyon üretme.
- summary alanı ASLA yüzeysel 2-3 cümleye sıkıştırılmasın; toplantının uzunluğu ve içeriğiyle orantılı, açıklayıcı ve kapsamlı olsun:
  * İlk paragrafta toplantının genel amacını ve temel sonucunu özetle.
  * Ardından ele alınan her ana başlık için "\\n\\n### Konu Başlığı\\n" formatıyla alt başlık açıp tartışılan detayları, gerekçeleri ve önemli noktaları açıklayıcı maddelerle (- ...) anlat (kısa toplantıda 2-3 başlık, 1-2 saatlik toplantıda 5-10 kapsamlı konu başlığı).
- open_issues alanına karara bağlanamayan, bilgi/onay bekleyen, risk oluşturan veya sonraki toplantıya devreden açık konuları yaz.
- todos içindeki her aksiyon için owner_name alanını Kayıtlı Ekip / Personalar ve Toplantı Katılımcıları listesinden eşleştirip tam adıyla doldur; kimseyle ilişkilendirilemiyorsa boş bırak.
- Etiketler küçük harfli, tek kelime veya tireli olsun (ör. "mimari", "veri-ambari"), en fazla 5 adet.
- suggested_title 3-6 kelime olsun ve tarih içermesin.

Çıktı şeması:
{
  "suggested_title": "string",
  "suggested_tags": ["string"],
  "summary": "Genel bakış paragrafı + ### Konu Başlığı alt başlıklarıyla detaylı açıklayıcı özet",
  "speaker_mapping": {"Konuşmacı A": "Gerçek Kişi Adı (emin değilsen boş bırak)"},
  "references": ["Referans verilen sistem, proje kodu, doküman veya ekip"],
  "decisions": [{"decision_text": "string", "related_person": "isim veya boş"}],
  "open_issues": [{"issue_text": "açık kalan konu veya risk", "owner_or_waiting_on": "kimden/hangi ekipten bekleniyor veya boş"}],
  "todos": [{"title": "kısa aksiyon başlığı", "context": "1-2 cümlelik açıklayıcı bağlam", "owner_name": "isim veya boş", "due_date": "YYYY-MM-DD (toplantıda tarih belirtildiyse, yoksa boş)", "priority": "Yüksek | Orta | Düşük"}]
}"""

DAILY_SYSTEM_PROMPT = SYSTEM_PROMPT.replace(
    '"todos": [{"title": "kısa aksiyon başlığı", "context": "1-2 cümlelik açıklayıcı bağlam", "owner_name": "isim veya boş", "due_date": "YYYY-MM-DD (toplantıda tarih belirtildiyse, yoksa boş)", "priority": "Yüksek | Orta | Düşük"}]\n}',
    '"daily_logs": [{"person_name": "ekip üyesi tam adı", "completed_work": "tamamladığı işler (yoksa boş)", "new_or_ongoing_work": "üzerinde çalışmaya devam ettiği işler (yoksa boş)", "planned_work": "planladığı sonraki işler (bahsettiyse, yoksa boş)", "blockers": "varsa engel/bloker (yoksa boş)"}],\n'
    '  "todos": [{"title": "kısa aksiyon başlığı", "context": "1-2 cümlelik açıklayıcı bağlam", "owner_name": "isim veya boş", "due_date": "YYYY-MM-DD (toplantıda tarih belirtildiyse, yoksa boş)", "priority": "Yüksek | Orta | Düşük"}]\n}'
) + """

DAILY (AGILE) EK KURALI:
- Bu bir günlük Agile Daily toplantısıdır. Toplantıda söz alan TÜM ekip üyelerini tek tek `daily_logs` dizisine ekle.
- Her çalışan için sırasıyla: (1) tamamladığı iş (`completed_work`), (2) devam ettiği iş (`new_or_ongoing_work`), (3) bahsettiyse planladığı iş (`planned_work`) ve (4) varsa engel/bloker (`blockers`) bilgilerini eksiksiz çıkar."""

CHUNK_PROMPT = """Aşağıda uzun bir toplantı transkriptinin {idx}/{total}. bölümü var.
Bu bölümdeki TÜM önemli bilgileri kaybetmeden, konu başlıkları altında detaylı ve Türkçe not al:
- Konuşulan her konu başlığı ve tartışılan teknik/iş detayları
- Alınan kararlar (kimle ilgili)
- Açık kalan konular, belirsizlikler ve riskler (kimden bilgi/onay bekleniyor)
- Aksiyonlar (sorumlusu, önceliği, bahsedildiyse termin tarihi)
- Eğer ekip üyeleri günlük iş durumlarını paylaşıyorsa her kişi için ayrı ayrı: tamamladığı iş, devam ettiği iş, planladığı iş ve varsa blokeri
- Referans verilen sistem, proje kodu ve dokümanlar.
İsimleri ve teknik terimleri koru. Sadece detaylı notları yaz, JSON üretme."""


def _client(cfg: dict[str, Any]):
    from openai import OpenAI

    llm = cfg["llm"]
    base_url = (llm.get("base_url") or "").strip()
    if not base_url:
        raise LLMError("LLM Base URL ayarlanmamış (Ayarlar > LLM).")
    if not (llm.get("model") or "").strip():
        raise LLMError("LLM model adı ayarlanmamış (Ayarlar > LLM).")
    return OpenAI(base_url=base_url, api_key=(llm.get("api_key") or "not-needed"),
                  timeout=float(llm.get("timeout_seconds") or 300), max_retries=1)


def _chat(cfg: dict[str, Any], messages: list[dict[str, str]], json_mode: bool) -> str:
    llm = cfg["llm"]
    client = _client(cfg)
    kwargs: dict[str, Any] = {
        "model": llm["model"].strip(),
        "messages": messages,
        "temperature": float(llm.get("temperature") if llm.get("temperature") is not None else 0.2),
    }
    if json_mode and llm.get("use_json_mode", True):
        kwargs["response_format"] = {"type": "json_object"}
    try:
        resp = client.chat.completions.create(**kwargs)
    except Exception as exc:
        if "response_format" in kwargs and _looks_like_format_error(exc):
            kwargs.pop("response_format")
            resp = client.chat.completions.create(**kwargs)
        else:
            raise LLMError(f"LLM isteği başarısız: {exc}") from exc
    try:
        return resp.choices[0].message.content or ""
    except (AttributeError, IndexError) as exc:
        raise LLMError("LLM boş yanıt döndürdü.") from exc


def _looks_like_format_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(k in text for k in ("response_format", "json_object", "unsupported", "not supported", "400"))


def extract_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.MULTILINE).strip()
    # <think>...</think> gibi akıl yürütme bloklarını temizle
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise LLMError("LLM yanıtında JSON bulunamadı.")
        try:
            data = json.loads(text[start:end + 1])
        except json.JSONDecodeError as exc:
            raise LLMError(f"LLM yanıtı geçerli JSON değil: {exc}") from exc
    if not isinstance(data, dict):
        raise LLMError("LLM yanıtı JSON nesnesi değil.")
    return data


def _str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return "; ".join(_str(x) for x in v if _str(x))
    s = str(v).strip()
    return "" if s.lower() in ("null", "none", "boş", "bos", "yok", "-", "n/a") else s


def _list_of_dicts(v: Any, keys: list[str], required: str) -> list[dict[str, str]]:
    out = []
    for item in v if isinstance(v, list) else []:
        if isinstance(item, str):
            item = {required: item}
        if not isinstance(item, dict):
            continue
        row = {k: _str(item.get(k)) for k in keys}
        if row[required]:
            out.append(row)
    return out


def normalize_result(data: dict[str, Any], meeting_type: str) -> dict[str, Any]:
    tags = data.get("suggested_tags") or data.get("tags") or []
    if isinstance(tags, str):
        tags = re.split(r"[,;]", tags)
    refs = data.get("references") or []
    if isinstance(refs, str):
        refs = [r for r in re.split(r"[\n;]", refs)]
    raw_map = data.get("speaker_mapping")
    speaker_mapping: dict[str, str] = {}
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            ks, vs = _str(k), _str(v)
            if ks and vs:
                speaker_mapping[ks] = vs
    result = {
        "suggested_title": _str(data.get("suggested_title") or data.get("title")).strip(" .\"'") or "Toplantı",
        "suggested_tags": [t for t in (_str(x).lstrip("#").lower().replace(" ", "-") for x in tags) if t][:8],
        "summary": _str(data.get("summary")),
        "speaker_mapping": speaker_mapping,
        "references": [r for r in (_str(x) for x in refs) if r],
        "decisions": _list_of_dicts(data.get("decisions"), ["decision_text", "related_person"], "decision_text"),
        "open_issues": _list_of_dicts(data.get("open_issues"), ["issue_text", "owner_or_waiting_on"], "issue_text"),
        "todos": _list_of_dicts(data.get("todos"), ["title", "context", "owner_name", "due_date", "priority"], "title"),
        "daily_logs": _list_of_dicts(data.get("daily_logs"),
                                     ["person_name", "completed_work", "new_or_ongoing_work", "planned_work", "blockers"], "person_name"),
        "persona_notes": _list_of_dicts(data.get("persona_notes"), ["person_name", "note_text"], "note_text"),
    }
    for t in result["todos"]:
        p_low = (t.get("priority") or "").lower()
        if p_low in ("yüksek", "yuksek", "high", "1"):
            t["priority"] = "Yüksek"
        elif p_low in ("düşük", "dusuk", "low", "3"):
            t["priority"] = "Düşük"
        else:
            t["priority"] = "Orta"
        m_due = re.match(r"^(\d{4}-\d{2}-\d{2})", t.get("due_date") or "")
        t["due_date"] = m_due.group(1) if m_due else ""
    result["persona_notes"] = [n for n in result["persona_notes"] if n["person_name"]]
    if meeting_type != "DAILY":
        result["daily_logs"] = []
    return result


def _format_bookmarks(bookmarks: list[dict[str, Any]]) -> str:
    if not bookmarks:
        return "(yok)"
    lines = []
    for b in bookmarks:
        sec = int(b.get("offset_seconds") or 0)
        lines.append(f"- [{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}] {b.get('note') or '(not yok)'}")
    return "\n".join(lines)


def _split_transcript(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    chunks, current, size = [], [], 0
    for line in text.splitlines():
        if size + len(line) > max_chars and current:
            chunks.append("\n".join(current)); current, size = [], 0
        while len(line) > max_chars:
            chunks.append(line[:max_chars]); line = line[max_chars:]
        current.append(line); size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


def _format_personas(personas: list[dict[str, Any]] | None) -> str:
    if not personas:
        return "(kayıtlı persona yok)"
    lines = []
    for p in personas:
        name = _str(p.get("full_name"))
        role = _str(p.get("role_or_team"))
        aliases = _str(p.get("aliases"))
        if name:
            meta = []
            if role:
                meta.append(role)
            if aliases:
                meta.append(f"diğer adlar: {aliases}")
            lines.append(f"{name} ({', '.join(meta)})" if meta else name)
    return ", ".join(lines) or "(kayıtlı persona yok)"


def analyze_transcript(cfg: dict[str, Any], transcript: str, meeting_type: str,
                       bookmarks: list[dict[str, Any]] | None = None,
                       meeting_date: datetime | None = None, progress=None,
                       participants: list[str] | None = None,
                       personas: list[dict[str, Any]] | None = None,
                       unknown_speakers: list[str] | None = None,
                       pre_title: str = "",
                       agenda: str = "") -> dict[str, Any]:
    transcript = (transcript or "").strip()
    if not transcript:
        raise LLMError("Transkript boş; analiz edilecek içerik yok.")
    meeting_type = "DAILY" if meeting_type == "DAILY" else "GENERAL"
    glossary = ", ".join(config.glossary_terms(cfg)) or "(tanımlı değil)"
    user_name = _str(cfg.get("user_name")) or "(belirtilmemiş)"
    participants_txt = ", ".join(p.strip() for p in (participants or []) if p and p.strip()) or "(belirtilmemiş)"
    personas_txt = _format_personas(personas)
    unknown_txt = ", ".join(unknown_speakers or []) or "(yok)"
    pre_title_txt = _str(pre_title) or "(belirtilmemiş)"
    agenda_txt = _str(agenda) or "(belirtilmemiş)"
    max_chars = int(cfg["llm"].get("max_chars_per_request") or 48000)
    chunks = _split_transcript(transcript, max_chars)
    body_label = "Transkript"
    body = transcript
    if len(chunks) > 1:
        notes = []
        for i, chunk in enumerate(chunks, 1):
            if progress:
                progress(f"Uzun transkript bölüm {i}/{len(chunks)} özetleniyor")
            notes.append(_chat(cfg, [
                {"role": "system", "content": CHUNK_PROMPT.format(idx=i, total=len(chunks))
                 + f"\nKurum Sözlüğü: {glossary}\nKayıtlı Personalar: {personas_txt}"},
                {"role": "user", "content": chunk},
            ], json_mode=False))
        body_label = "Toplantı bölüm notları (uzun transkriptten çıkarıldı)"
        body = "\n\n".join(f"### Bölüm {i}\n{n}" for i, n in enumerate(notes, 1))
    if progress:
        progress("LLM yapısal analiz üretiyor")
    user = (
        f"Tarih: {(meeting_date or datetime.now()).strftime('%Y-%m-%d')}\n"
        f"Ön Toplantı Başlığı: {pre_title_txt}\n"
        f"Toplantı Gündemi / Odak Noktaları: {agenda_txt}\n"
        f"Kullanıcı ([Ben]): {user_name}\n"
        f"Bu Toplantının Katılımcıları: {participants_txt}\n"
        f"Kayıtlı Ekip / Personalar (Ad - Rol): {personas_txt}\n"
        f"Kurum Terimleri & Kısaltmalar: {glossary}\n"
        f"Eşleştirilecek Konuşmacı Etiketleri: {unknown_txt}\n"
        f"İşaretler (Bookmark):\n{_format_bookmarks(bookmarks or [])}\n\n"
        f"{body_label}:\n{body}"
    )
    messages = [
        {"role": "system", "content": DAILY_SYSTEM_PROMPT if meeting_type == "DAILY" else SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]
    raw = _chat(cfg, messages, json_mode=True)
    try:
        data = extract_json(raw)
    except LLMError:
        log.info("LLM JSON üretmedi, düzeltme isteniyor")
        raw = _chat(cfg, messages + [
            {"role": "assistant", "content": raw[:4000]},
            {"role": "user", "content": "Yanıtın geçerli JSON değildi. Sadece şemaya uygun tek bir JSON nesnesi döndür."},
        ], json_mode=True)
        data = extract_json(raw)
    return normalize_result(data, meeting_type)


def test_connection(cfg: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    reply = _chat(cfg, [
        {"role": "system", "content": "Kısa yanıt ver."},
        {"role": "user", "content": "Bağlantı testi. Sadece 'OK' yaz."},
    ], json_mode=False)
    return {"ok": True, "reply": reply.strip()[:200], "latency_ms": int((time.perf_counter() - started) * 1000),
            "model": cfg["llm"]["model"]}


def summary_markdown(report: dict[str, Any]) -> str:
    lines = [f"## {report.get('title') or report.get('suggested_title') or 'Toplantı'}", ""]
    tags = report.get("tags") or report.get("suggested_tags") or []
    if tags:
        lines += [" ".join(f"#{t}" for t in tags), ""]
    if report.get("daily_logs"):
        lines.append("### Ekip Daily Durumu")
        for dl in report["daily_logs"]:
            lines.append(f"**{dl.get('person_name') or 'Kişi'}**")
            if dl.get("completed_work"):
                lines.append(f"- Tamamlanan: {dl['completed_work']}")
            if dl.get("new_or_ongoing_work"):
                lines.append(f"- Devam Eden: {dl['new_or_ongoing_work']}")
            if dl.get("planned_work"):
                lines.append(f"- Planlanan: {dl['planned_work']}")
            if dl.get("blockers"):
                lines.append(f"- Bloker: {dl['blockers']}")
            lines.append("")
    if report.get("summary"):
        lines += ["### Genel Bakış & Konuşulan Konular", report["summary"], ""]
    if report.get("decisions"):
        lines.append("### Alınan Kararlar")
        for d in report["decisions"]:
            who = f" _({d['related_person']})_" if d.get("related_person") else ""
            lines.append(f"- {d['decision_text']}{who}")
        lines.append("")
    if report.get("open_issues"):
        lines.append("### Açık Kalan Konular & Riskler")
        for oi in report["open_issues"]:
            who = f" _({oi['owner_or_waiting_on']})_" if oi.get("owner_or_waiting_on") else ""
            lines.append(f"- {oi['issue_text']}{who}")
        lines.append("")
    if report.get("todos"):
        lines.append("### Aksiyonlar")
        for t in report["todos"]:
            meta = []
            if t.get("owner_name"):
                meta.append(f"**{t['owner_name']}**")
            if t.get("priority"):
                meta.append(f"Öncelik: {t['priority']}")
            if t.get("due_date"):
                meta.append(f"Termin: {t['due_date']}")
            suffix = f" — {' · '.join(meta)}" if meta else ""
            check = "x" if str(t.get("status") or "").upper() == "CLOSED" else " "
            lines.append(f"- [{check}] {t['title']}{suffix}")
        lines.append("")
    refs = report.get("references") or []
    if not refs and report.get("references_text"):
        refs = [r.strip() for r in str(report["references_text"]).splitlines() if r.strip()]
    if refs:
        lines.append("### Referanslar")
        lines += [f"- {r}" for r in refs]
    return "\n".join(lines).strip() + "\n"


def _render_summary_blocks_html(text: str, esc) -> str:
    """### Alt Başlık ve - madde formatlı özeti temiz HTML bloklarına dönüştürür."""
    out: list[str] = []
    in_ul = False
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            if in_ul:
                out.append("</ul>"); in_ul = False
            continue
        if line.startswith("### ") or line.startswith("## "):
            if in_ul:
                out.append("</ul>"); in_ul = False
            heading = line.lstrip("#").strip()
            out.append(f"<h4 style=\"margin:10px 0 4px;color:#0f172a;font-size:14px;\">{esc(heading)}</h4>")
        elif line.startswith("- ") or line.startswith("* "):
            if not in_ul:
                out.append("<ul style=\"margin:0 0 8px;padding-left:20px;\">"); in_ul = True
            out.append(f"<li style=\"margin-bottom:3px;\">{esc(line[2:].strip())}</li>")
        else:
            if in_ul:
                out.append("</ul>"); in_ul = False
            out.append(f"<p style=\"margin:0 0 8px;\">{esc(line)}</p>")
    if in_ul:
        out.append("</ul>")
    return "".join(out)


def summary_html(report: dict[str, Any]) -> str:
    """Outlook / Teams yapıştırma ve .html indirme için temiz, kurumsal toplantı tutanağı."""
    import html as _html

    def esc(v: Any) -> str:
        return _html.escape(str(v or "").strip())

    title = esc(report.get("title") or report.get("suggested_title") or "Toplantı Tutanağı")
    tags = report.get("tags") or report.get("suggested_tags") or []
    parts = [
        "<div style=\"font-family:'Segoe UI',Arial,sans-serif;color:#0f172a;line-height:1.55;max-width:780px;\">",
        f"<h2 style=\"margin:0 0 8px 0;color:#0f172a;border-bottom:2px solid #43b029;padding-bottom:6px;\">{title}</h2>",
    ]
    if tags:
        pills = " ".join(
            f"<span style=\"display:inline-block;padding:2px 8px;margin-right:4px;border-radius:999px;"
            f"background:#f3fbf1;color:#2f891b;border:1px solid #bce3b2;font-size:12px;\">#{esc(t)}</span>"
            for t in tags
        )
        parts.append(f"<div style=\"margin-bottom:12px;\">{pills}</div>")
    if report.get("daily_logs"):
        parts.append(
            "<h3 style=\"margin:14px 0 6px;color:#2f891b;font-size:15px;\">Ekip Daily Durumu</h3>"
            "<table style=\"width:100%;border-collapse:collapse;font-size:13px;margin-bottom:12px;\">"
            "<thead><tr style=\"background:#f4f6fb;text-align:left;\">"
            "<th style=\"border:1px solid #dbe2ea;padding:6px 8px;\">Ekip Üyesi</th>"
            "<th style=\"border:1px solid #dbe2ea;padding:6px 8px;\">Tamamlanan</th>"
            "<th style=\"border:1px solid #dbe2ea;padding:6px 8px;\">Devam Eden</th>"
            "<th style=\"border:1px solid #dbe2ea;padding:6px 8px;\">Planlanan</th>"
            "<th style=\"border:1px solid #dbe2ea;padding:6px 8px;\">Bloker</th>"
            "</tr></thead><tbody>"
        )
        for dl in report["daily_logs"]:
            parts.append(
                f"<tr>"
                f"<td style=\"border:1px solid #dbe2ea;padding:6px 8px;\"><strong>{esc(dl.get('person_name'))}</strong></td>"
                f"<td style=\"border:1px solid #dbe2ea;padding:6px 8px;\">{esc(dl.get('completed_work') or '—')}</td>"
                f"<td style=\"border:1px solid #dbe2ea;padding:6px 8px;\">{esc(dl.get('new_or_ongoing_work') or '—')}</td>"
                f"<td style=\"border:1px solid #dbe2ea;padding:6px 8px;\">{esc(dl.get('planned_work') or '—')}</td>"
                f"<td style=\"border:1px solid #dbe2ea;padding:6px 8px;color:#be123c;\">{esc(dl.get('blockers') or '—')}</td>"
                f"</tr>"
            )
        parts.append("</tbody></table>")
    if report.get("summary"):
        parts.append("<h3 style=\"margin:14px 0 6px;color:#2f891b;font-size:15px;\">Genel Bakış &amp; Konuşulan Konular</h3>")
        parts.append(_render_summary_blocks_html(report["summary"], esc))
    if report.get("decisions"):
        parts.append("<h3 style=\"margin:14px 0 6px;color:#2f891b;font-size:15px;\">Alınan Kararlar</h3><ul style=\"margin:0 0 10px;padding-left:20px;\">")
        for d in report["decisions"]:
            who = f" <span style=\"color:#475569;\">({esc(d['related_person'])})</span>" if d.get("related_person") else ""
            parts.append(f"<li style=\"margin-bottom:4px;\">{esc(d.get('decision_text'))}{who}</li>")
        parts.append("</ul>")
    if report.get("open_issues"):
        parts.append("<h3 style=\"margin:14px 0 6px;color:#b45309;font-size:15px;\">Açık Kalan Konular &amp; Riskler</h3><ul style=\"margin:0 0 10px;padding-left:20px;\">")
        for oi in report["open_issues"]:
            who = f" <span style=\"color:#475569;\">({esc(oi['owner_or_waiting_on'])})</span>" if oi.get("owner_or_waiting_on") else ""
            parts.append(f"<li style=\"margin-bottom:4px;\">{esc(oi.get('issue_text'))}{who}</li>")
        parts.append("</ul>")
    if report.get("todos"):
        parts.append(
            "<h3 style=\"margin:14px 0 6px;color:#2f891b;font-size:15px;\">Aksiyonlar</h3>"
            "<table style=\"width:100%;border-collapse:collapse;font-size:13px;margin-bottom:12px;\">"
            "<thead><tr style=\"background:#f4f6fb;text-align:left;\">"
            "<th style=\"border:1px solid #dbe2ea;padding:6px 8px;\">Aksiyon</th>"
            "<th style=\"border:1px solid #dbe2ea;padding:6px 8px;\">Sorumlu</th>"
            "<th style=\"border:1px solid #dbe2ea;padding:6px 8px;\">Öncelik</th>"
            "<th style=\"border:1px solid #dbe2ea;padding:6px 8px;\">Termin</th>"
            "</tr></thead><tbody>"
        )
        for t in report["todos"]:
            ctx = f"<div style=\"color:#64748b;font-size:12px;\">{esc(t['context'])}</div>" if t.get("context") else ""
            parts.append(
                f"<tr>"
                f"<td style=\"border:1px solid #dbe2ea;padding:6px 8px;\"><strong>{esc(t.get('title'))}</strong>{ctx}</td>"
                f"<td style=\"border:1px solid #dbe2ea;padding:6px 8px;\">{esc(t.get('owner_name') or '—')}</td>"
                f"<td style=\"border:1px solid #dbe2ea;padding:6px 8px;\">{esc(t.get('priority') or 'Orta')}</td>"
                f"<td style=\"border:1px solid #dbe2ea;padding:6px 8px;\">{esc(t.get('due_date') or '—')}</td>"
                f"</tr>"
            )
        parts.append("</tbody></table>")
    refs = report.get("references") or []
    if not refs and report.get("references_text"):
        refs = [r.strip() for r in str(report["references_text"]).splitlines() if r.strip()]
    if refs:
        parts.append("<h3 style=\"margin:14px 0 6px;color:#2f891b;font-size:15px;\">Referanslar</h3><ul style=\"margin:0 0 10px;padding-left:20px;\">")
        for r in refs:
            parts.append(f"<li>{esc(r)}</li>")
        parts.append("</ul>")
    parts.append("<div style=\"margin-top:14px;font-size:11px;color:#64748b;\">KâTip ile oluşturuldu.</div></div>")
    return "".join(parts)
