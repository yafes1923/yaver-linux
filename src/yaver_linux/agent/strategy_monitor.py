"""Lightweight, bounded runtime strategy reassessment, completion & resource monitor.

Tracks per-turn tool-call patterns in O(1) without extra model calls or reflection loops.
When repetitive, resource-heavy, stagnant, or background-window desktop interaction patterns
are detected, returns a single concise Turkish reassessment note (at most once per pattern
per turn) so the model can discover cheaper interface affordances, focus background windows,
and verify requested deliverables before concluding.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any, Iterable

from .missing_tool import format_way, missing_program, unreadable_format, way_on


def _elide_middle(text: str, budget: int) -> tuple[str, int]:
    """Keep head + tail of a verbose string so root-cause errors and log tails survive truncation."""
    if len(text) <= budget:
        return text, 0
    if budget < 120:
        return text[:budget], len(text) - budget
    omitted = len(text) - budget
    marker = f"\n... [{omitted} karakter atlandı; tam kanıt için daraltılmış sorgu/satır aralığı kullan] ...\n"
    usable = max(60, budget - len(marker))
    head_len = int(usable * 0.40)
    tail_len = usable - head_len
    return text[:head_len] + marker + text[-tail_len:], omitted


def truncate_tool_payload(
    cleaned_data: dict[str, Any],
    *,
    capability: str,
    ok: bool,
    summary: str,
    max_chars: int = 7000,
) -> str:
    """Evidence-preserving structured JSON truncation for tool outputs exceeding `max_chars`.

    Never discards the entire JSON payload when a diagnostic tool returns >7 KB.
    Always preserves error/warning/metadata fields and applies head+tail middle-elision
    to verbose text and list fields so the model still sees actual errors and log tails.
    """
    full_text = json.dumps(cleaned_data, ensure_ascii=False, default=str, separators=(",", ":"))
    if len(full_text) <= max_chars:
        return full_text

    original_chars = len(full_text)
    priority_keys = (
        "ok", "verified", "capability", "error", "error_category", "safe_alternatives",
        "strategy_note", "returncode", "exit_code", "status", "path", "unit", "target",
        "count", "total", "warnings", "matched", "active", "state",
    )
    out: dict[str, Any] = {"ok": ok, "capability": capability}
    for k in priority_keys:
        if k in cleaned_data and k not in out:
            val = cleaned_data[k]
            if isinstance(val, str):
                out[k] = val[:600]
            elif isinstance(val, list):
                out[k] = val[:10]
            else:
                out[k] = val
    if summary and "summary" not in out:
        out["summary"] = str(summary)[:600]

    # Budget remaining characters across verbose diagnostic fields using head+tail elision
    remaining_keys = [k for k in cleaned_data if k not in out]
    out["data_truncated"] = True
    out["original_chars"] = original_chars
    out["omitted_evidence_hint"] = (
        "Çıktı kısaltıldı; hata ve baş/son bağlamı korundu. "
        "Atlanan bölüm gerekirse daha dar filtre, satır aralığı veya alt hedefle tekrar sorgula."
    )
    base_len = len(json.dumps(out, ensure_ascii=False, default=str, separators=(",", ":")))
    budget = max(800, max_chars - base_len - 180)
    omitted_total = 0

    if remaining_keys:
        per_key = max(350, budget // max(1, min(len(remaining_keys), 6)))
        for k in remaining_keys:
            if budget <= 120:
                omitted_total += len(json.dumps(cleaned_data[k], ensure_ascii=False, default=str))
                continue
            val = cleaned_data[k]
            alloc = min(per_key, budget)
            if isinstance(val, str):
                elided, om = _elide_middle(val, alloc)
                out[k] = elided
                omitted_total += om
                budget -= len(elided) + len(k) + 8
            elif isinstance(val, list):
                if len(val) <= 6:
                    s_val = json.dumps(val, ensure_ascii=False, default=str, separators=(",", ":"))
                    if len(s_val) <= alloc:
                        out[k] = val
                        budget -= len(s_val) + len(k) + 8
                        continue
                head_items = val[:3]
                tail_items = val[-3:] if len(val) > 3 else []
                omitted_items = max(0, len(val) - len(head_items) - len(tail_items))
                compact_list = {
                    "total_items": len(val),
                    "omitted_items": omitted_items,
                    "head": head_items,
                    "tail": tail_items,
                }
                s_val = json.dumps(compact_list, ensure_ascii=False, default=str, separators=(",", ":"))
                if len(s_val) > alloc:
                    elided, om = _elide_middle(s_val, alloc)
                    out[k] = elided
                    omitted_total += om
                    budget -= len(elided) + len(k) + 8
                else:
                    out[k] = compact_list
                    omitted_total += omitted_items
                    budget -= len(s_val) + len(k) + 8
            elif isinstance(val, dict):
                s_val = json.dumps(val, ensure_ascii=False, default=str, separators=(",", ":"))
                if len(s_val) <= alloc:
                    out[k] = val
                    budget -= len(s_val) + len(k) + 8
                else:
                    elided, om = _elide_middle(s_val, alloc)
                    out[k] = elided
                    omitted_total += om
                    budget -= len(elided) + len(k) + 8
            else:
                out[k] = val
                budget -= 24

    out["omitted_chars"] = max(0, original_chars - len(json.dumps(out, ensure_ascii=False, default=str, separators=(",", ":"))))
    final_text = json.dumps(out, ensure_ascii=False, default=str, separators=(",", ":"))
    if len(final_text) > max_chars + 400:
        # Hard safety cap while still preserving error + head/tail summary
        safe_out = {
            "ok": ok,
            "capability": capability,
            "data_truncated": True,
            "original_chars": original_chars,
            "error": str(cleaned_data.get("error") or "")[:600],
            "error_category": str(cleaned_data.get("error_category") or ""),
            "safe_alternatives": list(cleaned_data.get("safe_alternatives") or [])[:4],
            "strategy_note": str(cleaned_data.get("strategy_note") or "")[:400],
            "summary": _elide_middle(str(summary or ""), max(600, max_chars - 1600))[0],
            "omitted_evidence_hint": out["omitted_evidence_hint"],
        }
        final_text = json.dumps(safe_out, ensure_ascii=False, default=str, separators=(",", ":"))
    return final_text


def compact_record_data(raw_data: dict[str, Any] | None) -> dict[str, Any]:
    """Keep RuntimeToolRecord.data bounded in RAM across long multi-step turns (100+ calls)."""
    if not isinstance(raw_data, dict):
        return {}
    drop_keys = frozenset({
        "image_data_url", "data_url", "png_data_url", "screenshot_data_url",
        "raw_html", "raw_text", "content", "text", "stdout", "stderr", "boxes", "clipboard_text",
    })
    source_list_keys = frozenset({"citations", "sources", "results", "pages", "items"})
    source_item_fields = (
        "url", "href", "title", "domain", "host", "source",
        "published", "date", "published_source", "provenance", "provider", "ok", "snippet",
    )
    out: dict[str, Any] = {}
    for k, v in raw_data.items():
        if k in drop_keys:
            continue
        if isinstance(v, (bool, int, float)) or v is None:
            out[k] = v
        elif isinstance(v, str):
            out[k] = v[:400]
        elif isinstance(v, list):
            if k in source_list_keys and any(isinstance(x, dict) and (x.get("url") or x.get("href")) for x in v[:5]):
                compact_rows: list[Any] = []
                for row in v[:20]:
                    if isinstance(row, dict):
                        compact_rows.append({
                            fk: (row[fk][:240] if isinstance(row[fk], str) else row[fk])
                            for fk in source_item_fields
                            if fk in row
                        })
                    else:
                        compact_rows.append(row)
                out[k] = compact_rows
            else:
                out[k] = v[:12] if len(v) <= 12 else {"count": len(v), "sample": v[:4]}
        elif isinstance(v, dict):
            if k == "card":
                # Preserve structured weather/UI card payloads intact (bounded keys).
                out[k] = dict(v)
                continue
            sub: dict[str, Any] = {}
            for sk, sv in list(v.items())[:16]:
                if sk in drop_keys:
                    continue
                if isinstance(sv, (bool, int, float)) or sv is None:
                    sub[sk] = sv
                elif isinstance(sv, str):
                    sub[sk] = sv[:240]
                elif isinstance(sv, (list, dict)):
                    sub[sk] = f"<{type(sv).__name__}:{len(sv)}>"
            out[k] = sub
    return out


CONSECUTIVE_IDENTICAL_CALL_LIMIT = 2
CONSECUTIVE_FAILURE_LIMIT = 2
CONSECUTIVE_METHOD_HARD_STOP = 3
_REPEATABLE_CALL_RE = re.compile(r"(?:wait|poll|sleep|scroll|press_key|next_page|tree_page)")

# Tools that reach the same end by different means. A failed tool is answered with the others of its row, in this order; a tool in
# several rows takes the first. Looking tools stand where the usual reason of a failure is a wrong name or an old state.
_WAYS: tuple[tuple[str, str, str], ...] = (
    ("web.search web.read_page web.read_pages web.search_images web.search_videos web.inspect_video_transcript research.news_digest research.ai_benchmarks "
     "research.software_release research.package_release_notes weather.forecast",
     "web.search web.read_pages browser.navigate desktop.open_url",
     "Aynı web/arama çağrısını yinelemek yerine farklı arama terimi dene veya sayfayı görünür/yalıtılmış tarayıcıyla açıp doğrula."),
    ("web.download_file", "browser.navigate web.read_page packages.discover_sources", "Bağlantı eskimiş olabilir: sayfadan güncel indirme adresini bul, başka güvenilir kaynağa bak."),
    ("browser.upload_file desktop.paste_image desktop.file_dialog_select media.transfer_image",
     "browser.upload_file desktop.file_dialog_select desktop.paste_image browser.open_local_preview",
     "Aynı görsel/dosya aktarım yöntemini tekrarlama; dosya yükleme penceresi, dosya seçici veya yerel önizleme doğrulaması gibi farklı bir aktarım yoluna geç."),
    ("browser.click_element browser.fill_input browser.navigate browser.wait_for browser.tabs",
     "browser.discover_elements browser.aria_snapshot desktop.open_url desktop.capture_screen",
     "Tarayıcı öğesi bulunamadıysa önce sayfa yapısını keşfet (`browser.discover_elements` / `browser.aria_snapshot`) veya kullanıcının açık tarayıcısında gözlemle ilerle."),
    ("browser.read_content browser.discover_elements browser.aria_snapshot browser.extract_structured browser.screenshot browser.batch_inspect_pages browser.discover_and_filter",
     "browser.read_content browser.aria_snapshot browser.screenshot web.read_page", "Sayfayı başka biçimde oku: metin, erişilebilirlik ağacı veya görüntü."),
    ("interaction.click_control interaction.click_ref interaction.set_text interaction.dismiss_dialog interaction.portal_input",
     "interaction.snapshot interaction.click_ref desktop.press_key desktop.click", "Pencerenin güncel hâlini yeniden oku; aynı işi menü, klavye kısayolu veya görünen düğmeyle yap."),
    ("interaction.discover interaction.probe interaction.read_state interaction.snapshot desktop.get_app_state desktop.get_tree_page desktop.inspect_region desktop.capture_screen desktop.ocr_image",
     "desktop.get_app_state desktop.capture_screen interaction.snapshot desktop.list_windows", "Pencere başka yoldan okunur: erişilebilirlik ağacı yoksa görüntü, görüntü yoksa ağaç."),
    ("desktop.click desktop.type_text desktop.set_value desktop.perform_action desktop.press_key desktop.drag desktop.run_batch desktop.quick_task desktop.scroll desktop.hover",
     "desktop.get_app_state desktop.perform_action desktop.press_key desktop.inspect_region",
     "Aynı fiziksel girdiyi tekrarlamak yerine erişilebilirlik ağacıyla (`desktop.get_app_state` + `desktop.perform_action`), klavye kısayoluyla (`desktop.press_key`) veya bölge incelemesiyle hedefi doğrula."),
    ("desktop.launch_app desktop.focus_app desktop.activate_window desktop.restart_app desktop.close_app desktop.set_window_state desktop.open_path desktop.open_url desktop.open_local_device",
     "desktop.discover_apps desktop.list_windows desktop.launch_app desktop.activate_window", "Uygulamanın veya pencerenin gerçek adını bul; açıksa onu öne getir, değilse o adla aç."),
    ("media.generate_image media.edit_image media.generate_images_batch", "media.generate_image media.edit_image web.search_images",
     "Görsel üretimini aynı parametrelerle yineleme; daha sade kompozisyon/parametrelerle farklı bir görsel yöntemi dene veya kullanıcı izin veriyorsa doğrulanmış kaynak görseli kullan."),
    ("media.control media.status", "media.status desktop.list_windows interaction.click_control", "Hangi oynatıcının açık olduğuna bak; o pencerenin kendi düğmesini kullan."),
    ("office.create_document office.export_pdf office.create_spreadsheet office.create_presentation convert.files",
     "convert.files files.write_text convert.formats files.list",
     "Belge oluşturma aracı başarısız olduysa hedef klasörü kontrol et veya önce temiz HTML/Markdown üretip dönüştürme yolunu dene."),
    ("documents.read_document files.read_text", "files.stat documents.read_document convert.files desktop.open_path",
     "Uzantı yanıltabilir: dosyanın gerçek türüne bak, ona uygun okuyucuyla, dönüştürerek veya açıp görerek oku."),
    ("documents.combine_pdf", "documents.read_document convert.files files.stat", "Parçaları tek tek denetle; bozuk olanı dönüştür, sağlam olanlarla sürdür ve eksiği söyle."),
    ("archive.create archive.extract archive.list", "archive.list files.stat files.list", "Arşivin gerçek türüne ve bütünlüğüne bak; açılabilen parçaları çıkar."),
    ("files.find files.search_text files.list files.stat files.size files.user_folders workspace.inspect", "files.find files.user_folders files.search_text files.list",
     "Adı daha kısa yaz, başka klasöre veya içeriğe göre ara."),
    ("files.write_text files.patch_text files.revise_created_text files.mkdir files.copy files.move files.rename files.export_to_user_folder files.organize",
     "files.list files.stat files.write_text files.export_to_user_folder",
     "Aynı dosya işlemini tekrarlama; hedef klasörün varlığını ve çalışma alanı sınırlarını (`files.list`) doğrulayıp izinli konuma yaz."),
    ("files.trash files.trash_batch files.restore_trashed files.analyze_cleanup", "files.stat files.list files.find", "Dosyanın hâlâ orada olduğunu ve tam yolunu doğrula; başka bir dosyaya geçme."),
    ("video.render_motion_graphic video.render_timeline video.tts_export video.verify_output video.record_screen video.find_projects",
     "video.verify_output video.find_projects files.list",
     "Video üretim adımını aynı parametrelerle tekrarlama; mevcut proje çıktısını ve çalışma alanı yollarını kontrol edip yalnızca bozuk aşamayı yenile."),
    ("packages.prepare_install packages.discover_sources packages.install_user_release packages.verify_installed packages.discover_external_sources packages.build_user_release_from_source "
     "packages.run_user_release packages.repair_user_release_launcher packages.software_inventory",
     "packages.discover_sources packages.discover_external_sources system.inspect_executable web.search",
     "Aynı paket/kurulum çağrısını tekrarlama; önce paketin kurulu/mevcut durumunu doğrula veya yetki/depo engelini kullanıcıya açıkça bildir."),
    ("packages.prepare_uninstall packages.remove_user_release packages.prepare_app_update packages.update_user_release packages.prepare_system_update packages.execute_cleanup",
     "packages.software_inventory packages.verify_installed system.diagnose_update_errors", "Paketin gerçek adını, kaynağını ve sürümünü doğrula; hatanın kendisini tanıla."),
    ("admin.manage_service system.service_lifecycle", "system.service_status system.read_unit_config system.journal_query",
     "Birimin gerçek adına, kullanıcıya mı sisteme mi ait olduğuna ve son hatasına bak; sonra doğru birimle dene."),
    ("system.service_status system.services_failed system.services_inspect system.service_logs system.service_dependencies system.read_unit_config system.journal_query",
     "system.services_inspect system.journal_query system.service_status admin.inspect_state", "Aynı sistem sorgusunu tekrarlamak yerine daha dar kapsamlı veya farklı bir salt-okunur tanı aracıyla doğrulama yap."),
    ("admin.power_profile admin.set_sysctl admin.apply_dropin admin.set_permissions admin.rollback", "admin.inspect_state admin.list_operations system.read_unit_config",
     "Şimdiki değeri ve son yönetici işlemlerini oku; değişikliği, geri dönüşünü ve gereken izni yazıp hazırla."),
    ("system.network_inspect system.network_quality system.diagnose_network_dns system.process_network_usage", "system.network_inspect system.diagnose_network_dns system.journal_query",
     "Bağlantıyı başka katmandan incele: arayüz, ad çözümü, günlük."),
    ("system.diagnose_app_launch system.coredump_inspect system.verify_gui_app system.verify_python_script system.check_script_syntax", "system.inspect_executable system.journal_query desktop.discover_apps",
     "Programın dosyasına ve günlüğüne bak; hatayı başka yoldan yeniden üret."),
    ("system.disks_inspect system.storage_health system.inspect_disk_hogs system.app_storage_usage system.hardware_inventory system.privileged_hardware_info system.inspect_usb_state system.display_modes "
     "system.diagnose_hardware_audio_gpu", "system.hardware_inventory system.disks_inspect system.journal_query system.diagnostics", "Aynı bilgiyi başka salt-okunur araçtan al; olmayan değeri uydurma, okunamadığını söyle."),
    ("system.diagnose_performance system.processes_inspect system.diagnostics system.safe_command yaver.doctor", "system.processes_inspect system.diagnostics system.journal_query", "Ölçümü daha dar kapsamlı bir salt-okunur araçla al."),
    ("kde.apply_appearance kde.install_theme kde.inspect_themes kde.set_animation_speed kde.toggle_effect kde.set_window_behavior kde.set_show_desktop kde.apply_window_rule kde.manage_virtual_desktops",
     "kde.inspect_themes kde.inspect_desktop interaction.click_control", "Temanın veya ayarın kurulu adını oku; olmuyorsa aynı ayarı Sistem Ayarları penceresinden yap."),
    ("kde.add_desktop_widget kde.add_panel_widget kde.configure_widget kde.install_widget kde.remove_desktop_widget kde.replace_widget kde.widget_settings kde.discover_widgets kde.configure_panel "
     "kde.pin_app kde.unpin_app kde.reorder_pinned_apps kde.inspect_desktop", "kde.inspect_desktop kde.discover_widgets kde.widget_settings interaction.click_control",
     "Panelin ve bileşenlerin şimdiki hâlini oku, doğru kimlikle dene; olmuyorsa aynı işi düzenleme kipinden yap."),
    ("kde.undo_last_change", "kde.inspect_desktop kde.apply_appearance", "Şimdiki durumu oku ve eski değeri doğrudan uygula."),
    ("automation.create_task automation.control_task automation.list_tasks", "automation.list_tasks tasks.history", "Görevin kimliğini listeden oku; zamanlama ifadesini sadeleştir."),
    ("memory.save_note memory.update_note memory.delete_note memory.list_notes", "memory.list_notes", "Notun kimliğini listeden oku."),
    ("clipboard.read", "desktop.get_app_state files.read_text", "İçeriği kopyalandığı yerden doğrudan oku."),
)


# Whole words: "dizin" is a folder, no "izin"; "kaynak kotası yok" names no limit that ran out.
_ERROR_KINDS = (
    # Refused on purpose: no other way is looked for, whatever else the sentence says.
    ("permission", re.compile(r"\b(?:güvenli[kğ]|gizlilik)\s+(?:politikası|nedeniyle|gereği|kuralı|anayasası|için)|\berişim\w*\s+kapalı|\b(?:simgesel|sembolik)\s+bağlantı|\bsymlink|"
                              r"\b(?:hassas|gizli)\s+(?:dosya|veya|parola|kimlik)|\bkimlik\s+bilgisi|\bgüvensiz\b|dışına\s+(?:çık|taş)|\bkabul\s+edilmez|"
                              r"\bonaylı\b.*\b(?:yok|olmalı\w*)\b|\bonay\s+süresi|\bizinler\w*|\byasak\w*|\bizinli\s+değil|\bizinsiz\b|\bonayla(?:yın|yınız)?\b|"
                              r"\bkök\s+dizin\w*.*eklenemez|\btls\b.*doğrulanamadı|\bgüvenilmeyen\b|\bgüvenli\s+değil")),
    ("quota_exhausted", re.compile(r"\b(?:kota\w*\s+(?:\S+\s+)?(?:dol|bit|tüken(?!en)|aş)|\bkotası/\S+\s+dol|quota|rate\s+limit|429\b|limit\w*\s+(?:dol(?!dur)|aş|bit))")),
    ("timeout", re.compile(r"\btime\s?out|zaman\s+aşım|\btimed\s+out|\bsüre\w*\s+(?:doldu|aşıldı)")),
    ("permission", re.compile(r"\bpolkit|\bportal(?:\s+iz\w*|ı)?\b(?!\w)|\bizin\b(?:\s+(?:ver|yok|gerek|iste|red|redd)\w*)?|\bizni\w*|\biznin\w*|\byetki(?:n|niz|si|siz|sizsiniz|yok)?\b|\byetkisiz\w*|"
                              r"\bpermission|\bdenied\b|\bnot\s+permitted|\bonay(?:ı|ın|ınız|a)?\b\s*(?:gerek|ver|bek|iste|yok|olma|red)?|\breddet\w*|\breddedil\w*|\bistemedi\w*|\bsöyledin\b")),
    ("connection_lost", re.compile(r"\bbağlantı\w*\s+(?:kur|kes|kop|yok|hata|başarısız|redd|sağlan)\w*|\bconnection\b|\bnetwork\b|\boffline\b|\bçevrimdışı\b|\bdns\b|\bssl\b")),
    ("not_found", re.compile(r"bulunamadı|bulunamıyor|bulamadım|\bnot\s+found|\bno\s+such\b|\bselector\b|\b(?:dosya|dizin|klasör|öğe|pencere)\s+yok\b")),
)


def _normalize_error_kind(error_kind: str, error_text: str) -> str:
    raw = str(error_kind or "").strip().lower()
    if raw:
        return raw[:48]
    low = str(error_text or "").replace("İ", "i").casefold()
    for kind, form in _ERROR_KINDS:
        if form.search(low):
            return kind
    return "tool_failure"


def suggest_alternative_method(
    capability: str,
    *,
    error_kind: str = "",
    error_text: str = "",
    tried_capabilities: Iterable[str] = (),
    extra_alternatives: Iterable[str] = (),
) -> dict[str, Any]:
    """Return a safe, untried alternative method suggestion when a tool/method fails repeatedly."""
    cap = str(capability or "").strip()
    norm_kind = _normalize_error_kind(error_kind, error_text)
    tried = {str(c or "").strip() for c in tried_capabilities if str(c or "").strip()}
    if cap:
        tried.add(cap)

    if norm_kind == "permission":
        return {
            "failed_method": cap,
            "error_kind": norm_kind,
            "alternatives": [],
            "suggestion_tr": (
                "İzin, Polkit, KDE Portal veya kullanıcı onayı sınırını aşmaya çalışma; "
                "gerekiyorsa salt-okunur/izinli bir yol kullan ya da gerçek izin gereksinimini kullanıcıya açıkça bildir. "
                "Yalnız bu adım bekler: ona bağlı olmayan adımları bitir; bu adım için yapılacak işlemi, denetimi ve geri dönüşü hazırlayıp yaz."
            ),
            "should_stop_retrying": True,
        }
    if norm_kind == "quota_exhausted":
        return {
            "failed_method": cap,
            "error_kind": norm_kind,
            "alternatives": [],
            "suggestion_tr": (
                "Kota dolduğu için aynı çağrıyı tekrarlama; mevcut doğrulanmış çıktıları kontrol noktasında koru "
                "ve kota yenilendiğinde ya da başka sağlayıcıyla kalınan yerden devam et."
            ),
            "should_stop_retrying": True,
        }

    candidates: list[str] = []
    for ext in extra_alternatives:
        e_str = str(ext or "").strip()
        if e_str and e_str not in tried and e_str not in candidates:
            candidates.append(e_str)

    suggestion_tr = ""
    for tools, others, note in _WAYS:
        if cap in tools.split():
            candidates += [a for a in others.split() if a not in tried and a not in candidates]
            suggestion_tr = note
            break

    if not suggestion_tr:
        if norm_kind in ("timeout", "connection_lost"):
            suggestion_tr = (
                "Bağlantı veya zaman aşımı nedeniyle aynı adımı körlemesine tekrarlama; "
                "yerel/alternatif bir kaynak kontrol et veya kontrol noktasını saklayıp kullanıcıya bildir."
            )
        else:
            suggestion_tr = (
                f"'{cap or 'ilgili yöntem'}' ardışık başarısız oldu; aynı parametrelerle yeniden deneme, "
                "farklı ve güvenli bir araç/yönteme geç veya gerçek engeli kullanıcıya dürüstçe bildir."
            )

    if (
        norm_kind == "not_found"
        or re.search(r"kurulu değil|yüklü değil|command not found|no module named", str(error_text or ""), re.I)
    ):
        if not missing_program(error_text):
            missing_note = (
                "Eksik araç/program nedeniyle görevi bırakma: önce kurulu güvenli alternatif araçları değerlendir; "
                "kurulum gerekecekse önce güvenlik/bağımlılık denetimi (`packages.discover_sources`) ve kullanıcı onayı (`packages.prepare_install`) al."
            )
            suggestion_tr = f"{suggestion_tr} {missing_note}".strip()
        for pkg_alt in ("packages.discover_sources", "system.inspect_executable"):
            if pkg_alt not in tried and pkg_alt not in candidates:
                candidates.append(pkg_alt)

    if candidates:
        suggestion_tr = f"{suggestion_tr} Önerilen güvenli alternatifler: {', '.join(candidates[:3])}."

    root_cause_tr = f"[{norm_kind}] {str(error_text or '').strip()[:160]}".strip() if error_text else f"[{norm_kind}]"
    return {
        "failed_method": cap,
        "error_kind": norm_kind,
        "root_cause_tr": root_cause_tr,
        "alternatives": candidates[:4],
        "suggestion_tr": suggestion_tr,
        "should_stop_retrying": True,
    }


@dataclass
class TurnStrategyMonitor:
    """Bounded per-turn execution pattern, focus, completion, and frame-dedup tracker."""

    capabilities: list[str] = field(default_factory=list)
    full_screen_captures: int = 0
    ocr_calls: int = 0
    hover_calls: int = 0
    successful_hover_previews: int = 0
    inspect_region_calls: int = 0
    nav_cycles: int = 0
    consecutive_unchanged: int = 0
    visual_images_sent: int = 0
    deduplicated_images: int = 0
    sent_frame_signatures: set[str] = field(default_factory=set)
    artifacts_created: list[str] = field(default_factory=list)
    opened_targets: list[str] = field(default_factory=list)
    verified_outcomes: list[str] = field(default_factory=list)
    plan_steps: list[dict[str, str]] = field(default_factory=list)
    hypotheses: list[dict[str, str]] = field(default_factory=list)
    failed_call_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    consecutive_method_failures: dict[str, int] = field(default_factory=dict)
    method_failure_log: list[dict[str, Any]] = field(default_factory=list)
    alternatives_tried: list[dict[str, Any]] = field(default_factory=list)
    unresolved_failures: list[dict[str, str]] = field(default_factory=list)
    unverified_mutations: list[str] = field(default_factory=list)
    repeated_input_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    # Circuit breaker for ineffective identical inputs: signatures held until a fresh observation.
    blocked_inputs: dict[tuple[str, str], int] = field(default_factory=dict)
    breaker_trips: int = 0
    # Loop guard for every provider: the same call with the same arguments, back to back.
    last_call_signature: tuple[str, str] = ("", "")
    consecutive_identical_calls: int = 0
    _opened_in_background_target: str = ""
    _nudged: set[str] = field(default_factory=set)
    _guided: set[str] = field(default_factory=set)

    def reset(self) -> None:
        self.capabilities.clear()
        self.full_screen_captures = 0
        self.ocr_calls = 0
        self.hover_calls = 0
        self.successful_hover_previews = 0
        self.inspect_region_calls = 0
        self.nav_cycles = 0
        self.consecutive_unchanged = 0
        self.visual_images_sent = 0
        self.deduplicated_images = 0
        self.sent_frame_signatures.clear()
        self.artifacts_created.clear()
        self.opened_targets.clear()
        self.verified_outcomes.clear()
        self.plan_steps.clear()
        self.hypotheses.clear()
        self.failed_call_counts.clear()
        self.consecutive_method_failures.clear()
        self.method_failure_log.clear()
        self.alternatives_tried.clear()
        self.unresolved_failures.clear()
        self.unverified_mutations.clear()
        self.repeated_input_counts.clear()
        self.blocked_inputs.clear()
        self.breaker_trips = 0
        self.last_call_signature = ("", "")
        self.consecutive_identical_calls = 0
        self._opened_in_background_target = ""
        self._nudged.clear()
        self._guided.clear()

    def with_guide(self, capability: str, note: str) -> str:
        """Add the working rules of the field this call opens (once per turn) to the trusted note."""
        from .domain_guides import guides_for
        return "\n".join(x for x in (note, guides_for(str(capability or ""), self._guided)) if x)

    def update_plan(
        self,
        steps: list[dict[str, Any]] | None = None,
        hypotheses: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Record adaptive working plan steps and tested/ruled-out hypotheses for the active turn."""
        if isinstance(steps, list):
            cleaned_steps: list[dict[str, str]] = []
            for item in steps[:12]:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("step") or item.get("title") or "").strip()[:160]
                status = str(item.get("status") or "pending").strip().lower()
                if status not in ("pending", "in_progress", "completed", "blocked", "skipped"):
                    status = "pending"
                if title:
                    entry = {"step": title, "status": status}
                    verifier = str(item.get("verify_with") or "").strip()
                    if re.fullmatch(r"[a-z][a-z0-9_]*[.][a-z][a-z0-9_]*", verifier) and len(verifier) <= 96:
                        entry["verify_with"] = verifier
                    cleaned_steps.append(entry)
            self.plan_steps = cleaned_steps
        if isinstance(hypotheses, list):
            cleaned_hyps: list[dict[str, str]] = []
            for item in hypotheses[:8]:
                if not isinstance(item, dict):
                    continue
                hyp = str(item.get("hypothesis") or item.get("text") or "").strip()[:180]
                status = str(item.get("status") or "testing").strip().lower()
                if status not in ("testing", "confirmed", "ruled_out"):
                    status = "testing"
                evidence = str(item.get("evidence") or "").strip()[:160]
                if hyp:
                    cleaned_hyps.append({"hypothesis": hyp, "status": status, "evidence": evidence})
            self.hypotheses = cleaned_hyps
        return {
            "steps": list(self.plan_steps),
            "hypotheses": list(self.hypotheses),
            "pending_count": sum(1 for s in self.plan_steps if s["status"] in ("pending", "in_progress")),
            "blocked_count": sum(1 for s in self.plan_steps if s["status"] == "blocked"),
        }

    def completion_audit(self) -> dict[str, Any]:
        """Task-level completion verification across Codex, ACP, and OpenAI API."""
        pending = [s["step"] for s in self.plan_steps if s["status"] in ("pending", "in_progress")]
        blocked = [s["step"] for s in self.plan_steps if s["status"] == "blocked"]
        unresolved = list(self.unresolved_failures)
        unverified = list(self.unverified_mutations)
        clean = not (blocked or unresolved or unverified)
        reasons: list[str] = []
        if blocked:
            reasons.append(f"Engellenen adımlar: {', '.join(blocked[:3])}")
        if unresolved:
            caps = ", ".join(dict.fromkeys(u["capability"] for u in unresolved[:4]))
            reasons.append(f"Çözümlenmemiş araç hatası: {caps}")
        if unverified:
            reasons.append(f"Bağımsız doğrulanamayan işlem: {', '.join(dict.fromkeys(unverified[:3]))}")
        if pending and not clean:
            reasons.append(f"Bekleyen plan adımı: {len(pending)}")
        return {
            "complete_cleanly": clean,
            "blocked_steps": blocked,
            "pending_steps": pending,
            "unresolved_failures": unresolved,
            "unverified_mutations": unverified,
            "note_tr": " · ".join(reasons),
        }

    def should_deduplicate_frame(self, capability: str, raw_data: dict[str, Any] | None) -> bool:
        """Avoid uploading a byte-identical read-only overview or region crop twice.

        Interactive desktop actions (click, type_text, press_key, scroll, run_batch, etc.)
        always keep their visual feedback so small but meaningful UI changes are never hidden.
        """
        if not isinstance(raw_data, dict):
            return False
        if raw_data.get("force_image"):
            return False
        if capability == "desktop.inspect_region" and raw_data.get("crop_image_digest"):
            sig = "crop:" + str(raw_data["crop_image_digest"])
        elif capability == "desktop.capture_screen":
            sig = str(raw_data.get("frame_signature") or "").strip()
        else:
            return False
        if sig and sig in self.sent_frame_signatures:
            self.deduplicated_images += 1
            return True
        return False

    def record_sent_image(self, capability: str, raw_data: dict[str, Any] | None) -> None:
        self.visual_images_sent += 1
        if capability != "desktop.inspect_region":
            # Only the last screen the model saw counts: after click -> B, a return to screen A is news again.
            self.sent_frame_signatures = {s for s in self.sent_frame_signatures if s.startswith("crop:")}
        if not isinstance(raw_data, dict):
            return
        if capability == "desktop.capture_screen":
            sig = str(raw_data.get("frame_signature") or "").strip()
            if sig:
                self.sent_frame_signatures.add(sig)
        elif capability == "desktop.inspect_region" and raw_data.get("crop_image_digest"):
            self.sent_frame_signatures.add("crop:" + str(raw_data["crop_image_digest"]))

    @property
    def unfocused_target(self) -> str:
        return self._opened_in_background_target

    def should_compact_after_turn(self) -> bool:
        """Return True after heavy multi-step or visual turns so provider context stays lean."""
        return len(self.capabilities) >= 14 or self.visual_images_sent >= 5

    # Inputs that naturally repeat (list/page navigation, scrolling) get a much higher ceiling.
    _NAV_KEYS = frozenset({
        "up", "down", "left", "right", "arrowup", "arrowdown", "arrowleft", "arrowright",
        "pageup", "pagedown", "page_up", "page_down", "prior", "next", "tab", "shift+tab",
        "backspace", "delete", "del", "space", "ctrl+z", "ctrl+y", "ctrl+shift+z",
        "ctrl+plus", "ctrl+minus", "ctrl+equal", "ctrl+=", "ctrl+-", "plus", "minus",
    })
    _OBSERVATION_CAPS = frozenset({
        "desktop.capture_screen", "desktop.inspect_region", "desktop.get_app_state",
        "desktop.get_tree_page", "desktop.focused_window", "desktop.read_window_text",
    })
    REPEAT_LIMIT = 5
    REPEAT_LIMIT_NAV = 25

    def _repeat_limit(self, capability: str, params: dict[str, Any] | None) -> int:
        if capability in ("desktop.scroll", "desktop.hover"):
            return self.REPEAT_LIMIT_NAV
        if capability == "desktop.press_key":
            key = str((params or {}).get("key") or (params or {}).get("keys") or "").strip().lower().replace(" ", "")
            if key in self._NAV_KEYS:
                return self.REPEAT_LIMIT_NAV
        return self.REPEAT_LIMIT

    def _consecutive_identical_guard(self, cap: str, digest: str, read_only: bool) -> dict[str, Any] | None:
        """Refuse the third identical call in a row (same tool, same arguments, nothing in between).

        A repeated identical call cannot return new information or make new progress; it is the signature of a
        tool loop that burns rounds and tokens. Waiting/scrolling tools and physical desktop inputs (which have
        their own effect-based breaker) are exempt. Any different call re-arms the chain.
        """
        sig = (cap, digest)
        if not digest or sig != self.last_call_signature:
            self.last_call_signature = sig
            self.consecutive_identical_calls = 1
            return None
        self.consecutive_identical_calls += 1
        if (self.consecutive_identical_calls <= CONSECUTIVE_IDENTICAL_CALL_LIMIT
                or _REPEATABLE_CALL_RE.search(cap) or (cap.startswith("desktop.") and not read_only)):
            return None
        msg = (f"'{cap}' aynı argümanlarla art arda {self.consecutive_identical_calls}. kez istendi; çalıştırılmadı. "
               "Önceki sonucu kullan; hedef değişmediyse farklı bir yöntem dene ya da gerçek engeli bildir.")
        return {"ok": False, "verified": False, "not_executed": True, "repetition_blocked": True,
                "repeat_count": self.consecutive_identical_calls, "error": msg, "summary": msg}

    def suggest_alternative_method(
        self,
        capability: str,
        *,
        error_kind: str = "",
        error_text: str = "",
        extra_alternatives: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Suggest a safe, untried alternative method using this turn's failure history."""
        failed_caps = {c for c, cnt in self.consecutive_method_failures.items() if cnt > 0}
        return suggest_alternative_method(
            capability,
            error_kind=error_kind,
            error_text=error_text,
            tried_capabilities=failed_caps,
            extra_alternatives=extra_alternatives,
        )

    def seed_failed_methods(self, failed_methods: Iterable[Any] | None) -> None:
        """Load previously failed methods from a task checkpoint so resumed turns avoid repeating them."""
        for item in (failed_methods or ()):
            if isinstance(item, str):
                cap = item.strip()
                err_kind = "tool_failure"
                err_tr = ""
                cnt = CONSECUTIVE_FAILURE_LIMIT
                sugg = ""
            elif isinstance(item, dict):
                cap = str(item.get("method") or item.get("capability") or item.get("tool") or "").strip()
                err_kind = str(item.get("error_kind") or item.get("category") or "tool_failure").strip()
                err_tr = str(item.get("error_tr") or item.get("error") or "")[:180]
                cnt = max(1, int(item.get("count") or 1))
                sugg = str(item.get("suggested_alternative_tr") or item.get("alternative_tr") or "")[:220]
            else:
                continue
            if not cap:
                continue
            self.consecutive_method_failures[cap] = max(
                self.consecutive_method_failures.get(cap, 0),
                cnt,
            )
            alt_info = self.suggest_alternative_method(cap, error_kind=err_kind, error_text=err_tr)
            entry = {
                "method": cap,
                "error_kind": alt_info["error_kind"],
                "error_tr": err_tr,
                "count": self.consecutive_method_failures[cap],
                "suggested_alternative_tr": sugg or alt_info["suggestion_tr"],
                "alternatives": list(alt_info["alternatives"]),
            }
            self.method_failure_log = [
                m for m in self.method_failure_log if m.get("method") != cap
            ][-11:] + [entry]

    def export_failed_methods(self) -> list[dict[str, Any]]:
        """Return a checkpoint-ready copy of failed methods recorded during this turn."""
        return [dict(m) for m in self.method_failure_log]

    def export_alternatives_tried(self) -> list[dict[str, Any]]:
        """Return genuinely attempted alternative methods observed after a failure in this turn."""
        return [dict(a) for a in self.alternatives_tried]

    def _last_failure_entry(self, capability: str) -> dict[str, Any]:
        for entry in reversed(self.method_failure_log):
            if entry.get("method") == capability:
                return entry
        return {}

    def _record_alternative_attempt(self, capability: str, *, succeeded: bool) -> None:
        """Record when a genuinely different alternative method was tried after an earlier failure."""
        if not self.method_failure_log or not capability:
            return
        matched_failed: dict[str, Any] | None = None
        for entry in reversed(self.method_failure_log):
            failed_cap = str(entry.get("method") or "")
            if not failed_cap or failed_cap == capability:
                continue
            suggested = entry.get("alternatives") or ()
            same_prefix = "." in failed_cap and "." in capability and failed_cap.split(".", 1)[0] == capability.split(".", 1)[0]
            if capability in suggested or same_prefix:
                matched_failed = entry
                break
        if matched_failed is None:
            return
        failed_cap = str(matched_failed.get("method") or "")
        note = (
            f"'{failed_cap}' başarısız olduktan sonra alternatif olarak '{capability}' denendi "
            + ("ve başarılı oldu." if succeeded else "ancak bu alternatif de başarısız oldu.")
        )
        rec = {
            "failed_method": failed_cap,
            "alternative": capability,
            "succeeded": bool(succeeded),
            "note_tr": note,
        }
        self.alternatives_tried = [
            a for a in self.alternatives_tried
            if not (a.get("failed_method") == failed_cap and a.get("alternative") == capability)
        ][-11:] + [rec]

    def record_method_failure(
        self,
        capability: str,
        *,
        error_kind: str = "",
        error_text: str = "",
        arguments_digest: str = "",
        safe_alternatives: Iterable[str] = (),
        max_consecutive_failures: int = CONSECUTIVE_FAILURE_LIMIT,
    ) -> dict[str, Any]:
        """Record a method/tool failure and decide whether to stop retrying and switch strategy."""
        cap = str(capability or "").strip()
        digest_str = str(arguments_digest or "").strip()
        same_args = 0
        if digest_str:
            sig = (cap, digest_str)
            same_args = self.failed_call_counts.get(sig, 0) + 1
            self.failed_call_counts[sig] = same_args
        consec = self.consecutive_method_failures.get(cap, 0) + 1
        self.consecutive_method_failures[cap] = consec

        err_low = str(error_text or "").casefold()
        if error_kind == "user_takeover" or "kontrolü bıraktım" in err_low:
            alt_info = {
                "error_kind": "user_takeover",
                "alternatives": [],
                "suggestion_tr": "Kullanıcı müdahalesi nedeniyle kontrol duraklatıldı; sürdürmek için güncel görev kartındaki 'Devam Et' düğmesini kullanın.",
            }
        else:
            alt_info = self.suggest_alternative_method(
                cap,
                error_kind=error_kind,
                error_text=error_text,
                extra_alternatives=safe_alternatives,
            )
        limit = max(1, int(max_consecutive_failures))
        stop_retrying = (
            same_args >= limit
            or consec >= limit
            or alt_info["error_kind"] in ("permission", "quota_exhausted")
        )
        entry = {
            "method": cap,
            "error_kind": alt_info["error_kind"],
            "root_cause_tr": alt_info.get("root_cause_tr") or str(error_text or "")[:180],
            "error_tr": str(error_text or "")[:180],
            "count": consec,
            "suggested_alternative_tr": alt_info["suggestion_tr"],
            "alternatives": list(alt_info["alternatives"]),
        }
        self.method_failure_log = [
            m for m in self.method_failure_log if m.get("method") != cap
        ][-11:] + [entry]
        note_tr = ""
        if stop_retrying:
            note_tr = (
                f"[Tekrarlanan hata engeli: '{cap}' art arda {consec}. kez başarısız oldu. "
                f"Sonsuz yeniden deneme durduruldu. {alt_info['suggestion_tr']}]"
            )
        return {
            "capability": cap,
            "consecutive_failures": consec,
            "same_args_failures": same_args,
            "stop_retrying": stop_retrying,
            "error_kind": alt_info["error_kind"],
            "alternatives": list(alt_info["alternatives"]),
            "suggestion_tr": alt_info["suggestion_tr"],
            "note_tr": note_tr,
        }

    def preflight(
        self,
        capability: str,
        params: dict[str, Any] | None,
        *,
        arguments_digest: str,
        read_only: bool,
    ) -> dict[str, Any] | None:
        """Refuse an identical physical input that already succeeded too often without effect.

        The input is not sent. A fresh observation (capture/inspect/app state) re-arms one more attempt;
        twice the limit is a hard stop for the turn. Returns a tool result dict when blocked, else None.
        """
        cap = str(capability or "")
        digest_str = str(arguments_digest or "")
        # Stop infinite retry loops on consecutive failures of the exact same method/arguments
        same_fail_count = self.failed_call_counts.get((cap, digest_str), 0) if digest_str else 0
        consec_fail_count = self.consecutive_method_failures.get(cap, 0)
        last_fail = self._last_failure_entry(cap)
        last_err_kind = str(last_fail.get("error_kind") or "")
        last_err_tr = str(last_fail.get("error_tr") or "")
        hard_boundary_repeat = last_err_kind in ("permission", "quota_exhausted") and same_fail_count >= 1
        if (
            hard_boundary_repeat
            or same_fail_count >= CONSECUTIVE_FAILURE_LIMIT
            or consec_fail_count >= CONSECUTIVE_METHOD_HARD_STOP
        ):
            alt = self.suggest_alternative_method(cap, error_kind=last_err_kind, error_text=last_err_tr)
            attempts_n = max(same_fail_count, consec_fail_count)
            msg = (
                f"'{cap}' yöntemi art arda {attempts_n} kez başarısız olduğu için "
                f"sonsuz döngüyü önlemek amacıyla tekrar çalıştırılmadı. {alt['suggestion_tr']}"
            )
            return {
                "ok": False,
                "verified": False,
                "not_executed": True,
                "repetition_blocked": True,
                "alternative_suggested": bool(alt["alternatives"]),
                "error_kind": alt["error_kind"],
                "repeat_count": attempts_n,
                "safe_alternatives": list(alt["alternatives"]),
                "suggestion_tr": alt["suggestion_tr"],
                "error": msg,
                "summary": msg,
            }
        chain_block = self._consecutive_identical_guard(cap, digest_str, read_only)
        if chain_block is not None:
            return chain_block
        if not read_only:
            _nav_names = frozenset({"tab", "shift+tab", "iso_left_tab", "up", "down", "left", "right"})
            consec_nav = int(getattr(self, "consecutive_nav_keys", 0) or 0)
            if consec_nav >= 8:
                p = params if isinstance(params, dict) else {}
                wants_nav = False
                if cap == "desktop.press_key":
                    wants_nav = str(p.get("key") or "").strip().casefold().replace(" ", "") in _nav_names
                elif cap == "desktop.run_batch":
                    bsteps = p.get("steps") if isinstance(p.get("steps"), list) else []
                    nav_cnt = sum(
                        1 for s in bsteps if isinstance(s, dict)
                        and str(s.get("action") or "").strip().lower() == "press_key"
                        and str((s.get("args") or {}).get("key") or "").strip().casefold().replace(" ", "") in _nav_names
                    )
                    has_direct = any(
                        isinstance(s, dict) and str(s.get("action") or "").strip().lower()
                        in ("get_app_state", "perform_action", "set_value", "click")
                        for s in bsteps
                    )
                    wants_nav = nav_cnt >= 2 and not has_direct
                if wants_nav:
                    self.breaker_trips += 1
                    msg = (
                        f"Ardışık {consec_nav} yön/Tab tuşu gönderildi; kör klavye gezinmesi durduruldu. "
                        "Önce erişilebilirlik ağacını oku (`desktop.get_app_state`) ve `desktop.perform_action`/`desktop.set_value` "
                        "kullan ya da ekran görüntüsünden hedefi `desktop.click` ile doğrudan tıkla."
                    )
                    return {
                        "ok": False, "verified": False, "not_executed": True, "repetition_blocked": True,
                        "safe_alternatives": ["desktop.get_app_state", "desktop.perform_action", "desktop.click"],
                        "error": msg, "summary": msg,
                    }
        if read_only or not cap.startswith("desktop.") or not arguments_digest:
            return None
        sig = (cap, str(arguments_digest))
        count = self.repeated_input_counts.get(sig, 0)
        limit = self._repeat_limit(cap, params)
        if count < limit:
            return None
        allowance = self.blocked_inputs.get(sig, 0)
        if count < 2 * limit and allowance > 0:
            self.blocked_inputs[sig] = allowance - 1
            return None
        self.blocked_inputs[sig] = 0
        self.breaker_trips += 1
        hard = count >= 2 * limit
        msg = (
            f"Aynı girdi ('{cap}', aynı argümanlar) bu turda {count} kez başarıyla gönderildi ama görev ilerlemedi; "
            "bu deneme fiziksel olarak GÖNDERİLMEDİ. "
            + ("Bu girdi için tur sınırına ulaşıldı: farklı bir yöntem kullan veya gerçek durumu ve engeli kullanıcıya bildir."
               if hard else
               "Önce güncel durumu gözlemle (desktop_capture_screen / desktop_inspect_region / desktop_get_app_state); "
               "hedef değişmediyse odak/seçimi düzelt ya da menü, kısayol, desktop_set_value veya html ile tek seferde "
               "yapıştırma gibi farklı bir yönteme geç.")
        )
        return {
            "ok": False, "verified": False, "not_executed": True, "repetition_blocked": True,
            "repeat_count": count, "error": msg, "summary": msg,
        }

    def observe(
        self,
        capability: str,
        raw_data: dict[str, Any] | None = None,
        *,
        arguments_digest: str = "",
        read_only: bool = True,
    ) -> str:
        """Record a completed tool call and return an optional bounded reassessment note."""
        cap = str(capability or "").strip()
        data = raw_data if isinstance(raw_data, dict) else {}
        self.capabilities.append(cap)

        if cap == "task.update_plan":
            self.update_plan(data.get("steps"), data.get("hypotheses"))
            return ""

        if cap in ("desktop.get_app_state", "desktop.perform_action", "desktop.set_value", "desktop.click", "desktop.open_url") or cap.startswith("browser."):
            if bool(data.get("ok", True)):
                self.consecutive_nav_keys = 0
        elif cap == "desktop.run_batch" and bool(data.get("ok", True)):
            nks = int(data.get("nav_keys_sent") or 0)
            if nks > 0:
                self.consecutive_nav_keys = int(getattr(self, "consecutive_nav_keys", 0) or 0) + nks
            else:
                self.consecutive_nav_keys = 0
        elif cap == "desktop.run_batch" and any(isinstance(s, dict) and s.get("nav_key_loop_detected") for s in (data.get("steps") or ())):
            self.consecutive_nav_keys = max(int(getattr(self, "consecutive_nav_keys", 0) or 0), 8)

        if cap in self._OBSERVATION_CAPS and bool(data.get("ok", True)):
            # A fresh observation re-arms one more attempt for each input held by the breaker.
            for bsig in list(self.blocked_inputs):
                self.blocked_inputs[bsig] = 1
        if data.get("repetition_blocked"):
            return ""

        ok = bool(data.get("ok", True))
        if not ok:
            self._record_alternative_attempt(cap, succeeded=False)
            err_msg = str(data.get("error") or data.get("message") or data.get("summary") or "")[:180]
            err_cat = str(data.get("error_category") or data.get("error_kind") or "")
            self.unresolved_failures = [
                u for u in self.unresolved_failures if u.get("capability") != cap
            ][-7:] + [{"capability": cap, "error": err_msg}]
            fail_decision = self.record_method_failure(
                cap,
                error_kind=err_cat,
                error_text=err_msg,
                arguments_digest=str(arguments_digest or ""),
                safe_alternatives=data.get("safe_alternatives") or (),
            )
            name = "" if data.get("denied") or fail_decision["error_kind"] == "user_takeover" else missing_program(err_msg)
            ending = "" if data.get("denied") or name or fail_decision["error_kind"] == "user_takeover" else unreadable_format(err_msg)
            if ending and "format:" + ending not in self._guided:
                self._guided.add("format:" + ending)
                return " ".join(x for x in (fail_decision["note_tr"], format_way(ending)) if x)
            if name and "missing:" + name not in self._guided:
                self._guided.add("missing:" + name)
                return " ".join(x for x in (fail_decision["note_tr"], way_on(name)) if x)
            if fail_decision["stop_retrying"]:
                return fail_decision["note_tr"]
        else:
            self._record_alternative_attempt(cap, succeeded=True)
            # Successful execution resets consecutive failure counter & failed call digests for this capability
            if cap in self.consecutive_method_failures:
                self.consecutive_method_failures[cap] = 0
            for fsig in [k for k in self.failed_call_counts if k[0] == cap]:
                self.failed_call_counts.pop(fsig, None)
            # Successful execution clears unresolved failure for this capability (bounded recovery!),
            # AND fallback to browser/desktop tools recovers earlier web/browser search failures.
            if self.unresolved_failures:
                if cap in ("browser.navigate", "desktop.open_url", "desktop.capture_screen", "desktop.inspect_region", "web.read_page", "web.read_pages"):
                    self.unresolved_failures = [
                        u for u in self.unresolved_failures
                        if u.get("capability") != cap and not str(u.get("capability") or "").startswith(("web.", "browser."))
                    ]
                else:
                    self.unresolved_failures = [u for u in self.unresolved_failures if u.get("capability") != cap]
            _INTERMEDIATE_UI_CAPS = (
                "desktop.click", "desktop.double_click", "desktop.press_key", "desktop.scroll",
                "desktop.activate_window", "desktop.focus_app", "desktop.set_window_state",
                "desktop.open_url", "browser.navigate", "browser.click_element",
            )
            if not read_only:
                if data.get("verified") is False and cap not in self.unverified_mutations:
                    self.unverified_mutations.append(cap)
                elif data.get("verified") is True:
                    if cap in self.unverified_mutations:
                        self.unverified_mutations.remove(cap)
                    # A subsequent verified mutation reconciles earlier intermediate nav/click/key steps
                    self.unverified_mutations = [c for c in self.unverified_mutations if c not in _INTERMEDIATE_UI_CAPS]
            elif cap in ("desktop.capture_screen", "desktop.inspect_region", "browser.read_content", "browser.aria_snapshot", "browser.screenshot"):
                # Fresh visual/DOM inspection reconciles earlier intermediate UI navigation/click/key steps
                self.unverified_mutations = [c for c in self.unverified_mutations if c not in _INTERMEDIATE_UI_CAPS]

        # Track verifiable artifacts & opened targets for completion awareness and auditability
        if data.get("ok", True):
            if cap in (
                "files.write_text", "files.patch_text", "files.copy", "files.export_to_user_folder", "web.download_file",
                "office.create_document", "office.export_pdf", "office.create_spreadsheet", "office.create_presentation", "archive.create",
            ):
                for pk in ("created_path", "pdf_path", "absolute_path", "destination", "target_path", "path"):
                    pv = str(data.get(pk) or "").strip()
                    if pv and pv not in self.artifacts_created and len(self.artifacts_created) < 16:
                        self.artifacts_created.append(pv)
                        break
            elif cap in ("desktop.open_path", "desktop.open_url", "desktop.launch_app"):
                target_label = str(
                    data.get("target_app_id")
                    or (data.get("opened_window") or {}).get("app_id")
                    or data.get("app_id")
                    or data.get("target_path")
                    or data.get("url")
                    or ""
                ).strip()
                if target_label and target_label not in self.opened_targets and len(self.opened_targets) < 12:
                    self.opened_targets.append(target_label)
                if (data.get("opened_in_background") or
                        (cap == "desktop.launch_app" and data.get("window_verified") and data.get("window_focused") is False)):
                    self._opened_in_background_target = target_label or "açılan uygulama"
                elif data.get("focus_verified") or data.get("window_focused"):
                    self._opened_in_background_target = ""
            elif cap in ("desktop.focus_app", "desktop.activate_window", "desktop.focused_window"):
                focused = data.get("focused_window") or data.get("window") or {}
                target = str(data.get("app_id") or focused.get("app_id") or focused.get("wm_class") or "")
                if target and target.casefold().removesuffix(".desktop") == self._opened_in_background_target.casefold().removesuffix(".desktop"):
                    if cap == "desktop.focused_window" or data.get("focus_verified") or data.get("window_focused") or data.get("verified"):
                        self._opened_in_background_target = ""
            if data.get("verified") is True and len(self.verified_outcomes) < 16:
                s = str(data.get("summary") or "").strip()
                if len(s) > 140:  # mark the cut; the history card showed "…odaktak" otherwise
                    s = s[:139].rstrip() + "…"
                if s and s not in self.verified_outcomes:
                    self.verified_outcomes.append(s)

        if cap == "desktop.capture_screen":
            self.full_screen_captures += 1
        elif cap == "desktop.inspect_region":
            self.inspect_region_calls += 1
        elif cap == "desktop.hover":
            self.hover_calls += 1
            if data.get("ok", True) and data.get("hover_changed") is True:
                self.successful_hover_previews += 1

        ocr_backend = str(data.get("ocr_backend") or "").strip().lower()
        if ocr_backend and ocr_backend not in ("none", "skipped"):
            self.ocr_calls += 1

        change = data.get("frame_changed_vs_previous")
        if cap == "desktop.press_key" and "title_changed" in data:
            change = data["title_changed"]
        elif cap == "desktop.scroll" and "screen_changed" in data:
            change = data["screen_changed"]
        if isinstance(change, bool):
            if change is False:
                self.consecutive_unchanged += 1
            else:
                self.consecutive_unchanged = 0
        elif cap in ("desktop.click", "desktop.press_key", "desktop.scroll", "desktop.hover"):
            # Do not reset consecutive_unchanged until a visual observation proves change.
            pass

        # Detect repetitive open-view-back navigation cycles: click -> (capture|inspect) -> press_key
        if len(self.capabilities) >= 3:
            a, b, c = self.capabilities[-3], self.capabilities[-2], self.capabilities[-1]
            if a == "desktop.click" and b in ("desktop.capture_screen", "desktop.inspect_region") and c == "desktop.press_key":
                self.nav_cycles += 1

        # Detect unexpected browser/app hijacking caused by clicking an embedded link/splash area
        if ok and cap == "desktop.click":
            before_app = str(data.get("target_app") or data.get("expected_app") or "").casefold()
            after_fw = data.get("focused_window") if isinstance(data.get("focused_window"), dict) else {}
            after_app = str(after_fw.get("app_id") or after_fw.get("wm_class") or data.get("focused_app_id") or "").casefold()
            browsers = ("brave", "firefox", "chromium", "chrome", "vivaldi", "edge")
            if before_app and after_app and not any(b in before_app for b in browsers) and any(b in after_app for b in browsers):
                return (
                    f"[Yanlış tıklama koruması: '{before_app}' içindeki tıklama beklenmedik biçimde '{after_app}' "
                    "tarayıcısını öne getirdi (açılış ekranı/bağlantı tıklaması). Aynı bölgeye tekrar tıklama; "
                    "kullanıcının mevcut tarayıcı oturumuna dokunmadan hedef uygulamaya dön ve klavye kısayolu "
                    "(Esc/Enter) veya doğrulanmış farklı koordinat kullan.]"
                )

        # Successful but ineffective repetition: the same desktop input with identical arguments.
        if ok and not read_only and cap.startswith("desktop.") and arguments_digest:
            rsig = (cap, str(arguments_digest))
            count = self.repeated_input_counts[rsig] = self.repeated_input_counts.get(rsig, 0) + 1
            if count == 3 and "repeated_input" not in self._nudged:
                self._nudged.add("repeated_input")
                return (
                    f"[Tekrar engeli: '{cap}' aynı girdiyle {count}. kez gönderildi. Aynı diziyi yineleme; "
                    "önce güncel ekranı tek kez incele ve hedefin gerçekten değişip değişmediğini karşılaştır. "
                    "Değişmediyse yöntemi değiştir: odak/seçim kaybını düzelt, menü veya klavye kısayolu, "
                    "semantik eylem (desktop_perform_action/desktop_set_value) ya da biçimli içerik için "
                    "desktop_type_text içinde html alanıyla tek seferde yapıştırma kullan.]"
                )
            if count == 5 and "repeated_input_escalated" not in self._nudged:
                self._nudged.add("repeated_input_escalated")
                return (
                    f"[Tekrar sınırı: '{cap}' aynı girdiyle {count}. kez gönderildi. Bu yöntem ilerleme sağlamıyor; "
                    "farklı bir yönteme geç ya da elde edilen gerçek durumu ve engeli kullanıcıya dürüstçe bildir.]"
                )

        # 0. Background window opened after open_path/open_url/launch_app -> nudge to focus & verify
        if self._opened_in_background_target and "background_focus" not in self._nudged:
            focused_info = data.get("focused_window") if isinstance(data.get("focused_window"), dict) else {}
            focused_app = str(
                focused_info.get("app_id")
                or focused_info.get("wm_class")
                or data.get("focused_app_id")
                or ""
            ).casefold()
            if cap in ("desktop.open_path", "desktop.open_url", "desktop.launch_app") or (
                cap == "desktop.capture_screen" and ("yaver" in focused_app or self._opened_in_background_target)
            ):
                self._nudged.add("background_focus")
                target_name = self._opened_in_background_target
                return (
                    f"[Odak ve tamamlama notu: Hedef uygulama ({target_name}) arka planda kaldı. "
                    "Görevi yarım bırakıp kullanıcıdan ek komut istemeden önce `desktop_focus_app` veya "
                    "`desktop_activate_window` ile hedef pencereyi öne getir, odağı doğrula ve istenen "
                    "test/doğrulama adımlarını tamamla.]"
                )

        # 1. Repetitive open-view-back cycle without a working hover preview
        if self.nav_cycles >= 3 and self.successful_hover_previews == 0 and "nav_cycle" not in self._nudged:
            self._nudged.add("nav_cycle")
            return (
                "[Strateji yeniden değerlendirme: Art arda öğe aç–görüntüle–geri dön döngüsü tekrarlanıyor. "
                "Devam etmeden önce arayüzde daha ucuz bir kolaylık (ör. öğenin boş alanı yerine doğrudan "
                "avatar/simge/başlık bağlantısı üzerinde `desktop_hover`, arama kutusu, filtre, sıralama, "
                "klavye kısayolu veya doğrudan dosya/yapısal araç) olup olmadığını kontrol et; varsa stratejini "
                "değiştirip yalnız ölçütlere yaklaşan adayları ayrıntılı aç.]"
            )

        # 2. Excessive full-screen captures or OCR when lighter visual inspection suffices
        if (self.full_screen_captures >= 5 or self.ocr_calls >= 5) and "heavy_visual" not in self._nudged:
            self._nudged.add("heavy_visual")
            return (
                "[Kaynak verimliliği notu: Art arda çok sayıda tam ekran yakalama/OCR çalıştırıldı. "
                "Net okunabilen bölgelerde `desktop_inspect_region(run_ocr=false)` veya `desktop_hover` "
                "çok daha hızlı ve düşük kaynaklıdır; OCR'ı yalnızca küçük veya belirsiz değerler için etkinleştir.]"
            )

        # 3. Repeated unchanged frames
        if self.consecutive_unchanged >= 2 and "stagnant_frame" not in self._nudged:
            self._nudged.add("stagnant_frame")
            return (
                "[Gözlem notu: Ekran içeriği önceki kareyle aynı kaldı. Aynı adımı yinelemek yerine "
                "tıklama/odak hedefini, sayfa yüklenmesini veya alternatif bir etkileşimi gözden geçir.]"
            )

        return ""
