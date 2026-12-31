#!/usr/bin/env python3
"""천안시 동물보호센터 공개 홈페이지 데이터 동기화 스크립트.

국가동물보호정보시스템(공공데이터포털)에서 보호동물(공고중/보호중)과 최근 120일
보호종료 동물을 가져오고, 센터 구글시트 '현황판' 탭의 CSV를 내려받아
`data/animals.json`, `data/ended.json`, `data/sheet.json` 에 저장한다.

인증키는 환경변수 DATA_GO_KR_SERVICE_KEY 에서만 읽으며, 어떤 파일에도
기록하거나 화면에 출력하지 않는다. (GitHub Actions Secrets 전용)
"""

import csv
import io
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

API_URL = "https://apis.data.go.kr/1543061/abandonmentPublicService_v2/abandonmentPublic_v2"
CARE_REG_NO = "344449202100001"
SHELTER_NAME = "천안시 동물보호센터"
SHELTER_TEL = "010-5913-5119"
SHELTER_ADDR = "충청남도 천안시 동남구 목천읍 충절로 577"
START_DATE = "20250101"
ENDED_DAYS = 120

IMAGE_PREFIX = "http://openapi.animal.go.kr/openapi/service/rest/fileDownloadSrvc/files/shelter/"

SHEET_ID = "1RQ2iSTWlBhBwERHhS9ZBn5wq8qLkbEGaNv-jfd8Ya1A"
SHEET_NAME = "현황판"
SHEET_CSV_URL = (
    "https://docs.google.com/spreadsheets/d/" + SHEET_ID + "/gviz/tq?tqx=out:csv&sheet="
    + requests.utils.quote(SHEET_NAME)
)
SHEET_SOURCE_URL = "https://docs.google.com/spreadsheets/d/" + SHEET_ID + "/edit?usp=sharing"
SHEET_COLUMNS = [
    "구분", "축종", "입소", "소계", "귀가", "입양",
    "기증", "자연사", "기타", "보호", "입양률", "비고",
]

KST = timezone(timedelta(hours=9))
USER_AGENT = "CheonanAnimalShelterSiteSync/1.0"


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------------------
# 정규화 도우미
# ---------------------------------------------------------------------------

def norm_species(up_kind_nm, up_kind_cd):
    if str(up_kind_cd) == "417000" or up_kind_nm == "개":
        return "개"
    if str(up_kind_cd) == "422400" or up_kind_nm == "고양이":
        return "고양이"
    return "기타동물"


def norm_gender(sex_cd):
    if sex_cd == "M":
        return "수컷"
    if sex_cd == "F":
        return "암컷"
    return "미상"


def norm_neuter(yn):
    if yn == "Y":
        return "O"
    if yn == "N":
        return "X"
    return "미상"


def fmt_date(s):
    s = str(s or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s


def norm_status(process_state, state_hint):
    ps = str(process_state or "").strip()
    if "공고" in ps:
        return "공고중"
    if "보호" in ps:
        return "보호중" if state_hint == "protect" else "공고중"
    if "입양" in ps:
        return "입양완료"
    if "종료" in ps:
        return "신청마감"
    return "공고중" if state_hint == "notice" else "보호중"


def norm_image_url(raw):
    """이미지 주소를 항상 https 전체 주소로 정리한다(혼합 콘텐츠 방지)."""
    u = str(raw or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    elif not (u.startswith("http://") or u.startswith("https://")):
        u = IMAGE_PREFIX + u.lstrip("/")
    if u.startswith("http://"):
        u = "https://" + u[len("http://"):]
    return u


def clean_addr(addr):
    a = str(addr or "").strip()
    if not a:
        return ""
    # API 의 careAddr 에 붙어 오는 "문의전화 : ..." 꼬리를 잘라낸다.
    return re.split(r"\s{2,}|문의전화", a)[0].strip()


# ---------------------------------------------------------------------------
# 국가동물보호정보시스템 조회
# ---------------------------------------------------------------------------

def api_get(service_key, params, timeout=(5, 15)):
    q = dict(params)
    q["serviceKey"] = service_key
    q.setdefault("_type", "json")
    resp = requests.get(
        API_URL, params=q, timeout=timeout, headers={"User-Agent": USER_AGENT}
    )
    resp.raise_for_status()
    payload = resp.json()
    response = payload.get("response", {}) or {}
    header = response.get("header", {}) or {}
    code = str(header.get("resultCode") or "")
    if code and code != "00":
        msg = str(header.get("resultMsg") or "")
        # 오류 메시지에 키가 섞여 나올 수 있으므로 코드/사유만 짧게 남긴다.
        raise RuntimeError("API result " + code + " " + msg[:120])
    body = response.get("body", {}) or {}
    items = body.get("items")
    total = int(body.get("totalCount") or 0)
    if not items or not isinstance(items, dict):
        return [], total
    raw = items.get("item", [])
    if isinstance(raw, dict):
        raw = [raw]
    return raw, total


def fetch_state(service_key, state, bgnde, endde, rows_per_page=1000, max_pages=20):
    collected = []
    page = 1
    total = 0
    while page <= max_pages:
        raw, total = api_get(
            service_key,
            {
                "care_reg_no": CARE_REG_NO,
                "bgnde": bgnde,
                "endde": endde,
                "state": state,
                "numOfRows": rows_per_page,
                "pageNo": page,
            },
        )
        collected.extend(raw)
        if not raw or len(collected) >= total or len(raw) < rows_per_page:
            break
        page += 1
    return collected


def build_active_record(it, state_hint):
    dno = str(it.get("desertionNo") or "").strip()
    if not dno:
        return None
    photos = []
    for key in ("popfile1", "popfile2"):
        u = norm_image_url(it.get(key))
        if u and u not in photos:
            photos.append(u)
    species = norm_species(it.get("upKindNm"), str(it.get("upKindCd") or ""))
    kind_nm = str(it.get("kindNm") or species).strip()
    notice_no = str(it.get("noticeNo") or dno).strip()
    short_name = notice_no.split("-")[-1] if "-" in notice_no else kind_nm
    notice_sdt = fmt_date(it.get("noticeSdt"))
    notice_edt = fmt_date(it.get("noticeEdt"))
    return {
        "id": dno,
        "sp": species,
        "no": notice_no,
        "nm": f"{kind_nm} #{short_name}",
        "br": kind_nm,
        "cl": str(it.get("colorCd") or "").strip(),
        "ag": str(it.get("age") or "미상").strip(),
        "sx": norm_gender(it.get("sexCd")),
        "nt": norm_neuter(it.get("neuterYn")),
        "wt": str(it.get("weight") or "-").strip(),
        "st": norm_status(it.get("processState"), state_hint),
        "dt": fmt_date(it.get("happenDt")),
        "np": f"{notice_sdt} ~ {notice_edt}" if notice_sdt and notice_edt else "",
        "mk": str(it.get("specialMark") or "").strip(),
        "pl": str(it.get("happenPlace") or "").strip(),
        "ph": photos[:2],
    }


def build_ended_record(it):
    dno = str(it.get("desertionNo") or "").strip()
    if not dno:
        return None
    ps = str(it.get("processState") or "").strip()
    species = norm_species(it.get("upKindNm"), str(it.get("upKindCd") or ""))
    kind_nm = str(it.get("kindNm") or species).strip()
    notice_no = str(it.get("noticeNo") or dno).strip()
    short_name = notice_no.split("-")[-1] if "-" in notice_no else kind_nm
    notice_sdt = fmt_date(it.get("noticeSdt"))
    notice_edt = fmt_date(it.get("noticeEdt"))
    photos = []
    for key in ("popfile1", "popfile2"):
        u = norm_image_url(it.get(key))
        if u and u not in photos:
            photos.append(u)
    return {
        "id": dno,
        "sp": species,
        "no": notice_no,
        "nm": f"{kind_nm} #{short_name}",
        "br": kind_nm,
        "cl": str(it.get("colorCd") or "").strip(),
        "ag": str(it.get("age") or "미상").strip(),
        "sx": norm_gender(it.get("sexCd")),
        "nt": norm_neuter(it.get("neuterYn")),
        "wt": str(it.get("weight") or "-").strip(),
        "st": "입양완료" if "입양" in ps else "보호종료",
        "ps": ps,
        "dt": fmt_date(it.get("happenDt")),
        "np": f"{notice_sdt} ~ {notice_edt}" if notice_sdt and notice_edt else "",
        "mk": str(it.get("specialMark") or "").strip(),
        "pl": str(it.get("happenPlace") or "").strip(),
        "ph": photos[:2],
    }


def fetch_animals(service_key):
    today = datetime.now(KST)
    endde = today.strftime("%Y%m%d")
    merged = {}
    shelter_addr = ""

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            st: pool.submit(fetch_state, service_key, st, START_DATE, endde)
            for st in ("notice", "protect")
        }
        for st, fut in futures.items():
            raw_list = fut.result()
            for it in raw_list:
                addr = clean_addr(it.get("careAddr"))
                if addr:
                    shelter_addr = addr
                rec = build_active_record(it, st)
                if not rec:
                    continue
                # 같은 아이가 두 상태 모두에 걸쳐 오면 정보가 더 많은 쪽을 남긴다.
                prev = merged.get(rec["id"])
                if prev is None or (st == "protect" and prev.get("st") == "공고중"):
                    merged[rec["id"]] = rec

    animals = list(merged.values())
    animals.sort(key=lambda a: (a.get("dt") or "", a.get("no") or ""), reverse=True)
    counts = {"개": 0, "고양이": 0, "기타동물": 0}
    for a in animals:
        if a["sp"] in counts:
            counts[a["sp"]] += 1
    return {
        "ok": True,
        "shelter_name": SHELTER_NAME,
        "shelter_info": {
            "name": SHELTER_NAME,
            "tel": SHELTER_TEL,
            "addr": shelter_addr or SHELTER_ADDR,
        },
        "care_reg_no": CARE_REG_NO,
        "start_date": f"{START_DATE[:4]}-{START_DATE[4:6]}-{START_DATE[6:8]}",
        "total": len(animals),
        "counts": counts,
        "animals": animals,
    }


def fetch_ended(service_key):
    today = datetime.now(KST)
    bgnde = (today - timedelta(days=ENDED_DAYS)).strftime("%Y%m%d")
    endde = today.strftime("%Y%m%d")
    raw_list = fetch_state(service_key, "finish", bgnde, endde, rows_per_page=500, max_pages=10)
    items = []
    for it in raw_list:
        rec = build_ended_record(it)
        if rec:
            items.append(rec)
    items.sort(key=lambda a: (a.get("dt") or "", a.get("no") or ""), reverse=True)
    adopted = sum(1 for x in items if x["st"] == "입양완료")
    return {
        "ok": True,
        "days": ENDED_DAYS,
        "total": len(items),
        "counts": {"입양완료": adopted, "보호종료": len(items) - adopted},
        "items": items,
    }


# ---------------------------------------------------------------------------
# 구글시트 '현황판' 파싱
# ---------------------------------------------------------------------------

def parse_sheet_csv(text):
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return None
    header_idx = None
    for i, r in enumerate(rows[:5]):
        joined = " ".join((c or "").strip() for c in r)
        if "구분" in joined and "입소" in joined:
            header_idx = i
            break
    if header_idx is None:
        return None
    first = (rows[header_idx][0] or "").strip()
    m = re.search(r"(\d{4}\.\d{1,2}\.\d{1,2}\s*\[[^\]]+\])", first)
    date_label = m.group(1).strip() if m else ""
    title = first[: m.start()].strip() if m else first
    title = re.sub(r"\s*구분\s*$", "", title).strip()

    groups = []
    current = None
    for r in rows[header_idx + 1:]:
        if not r or all(not (c or "").strip() for c in r):
            continue
        cells = [(c or "").strip() for c in r]
        if len(cells) < 10:
            cells += [""] * (10 - len(cells))
        label = cells[0]
        kind = cells[1]
        if not kind:
            continue
        if label:
            current = {"label": label, "rows": []}
            groups.append(current)
        if current is None:
            continue
        vals = cells[2:10]
        rate = cells[10] if len(cells) > 10 else ""
        note = cells[11] if len(cells) > 11 else ""
        current["rows"].append({"kind": kind, "vals": vals, "rate": rate, "note": note})
    if not groups:
        return None

    summary = []
    for g in groups:
        total_row = next((x for x in g["rows"] if x["kind"] == "합계"), None)
        if total_row:
            v = total_row["vals"]
            summary.append({
                "label": g["label"],
                "in": v[0] if len(v) > 0 else "",
                "out": v[1] if len(v) > 1 else "",
                "care": v[7] if len(v) > 7 else "",
                "rate": total_row["rate"],
            })
    return {
        "ok": True,
        "title": title or "천안시 반려동물(유기/유실) 처리 현황",
        "date": date_label,
        "columns": SHEET_COLUMNS,
        "groups": groups,
        "summary": summary,
        "source_url": SHEET_SOURCE_URL,
    }


def fetch_sheet():
    resp = requests.get(SHEET_CSV_URL, timeout=(5, 12), headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    resp.encoding = "utf-8"
    parsed = parse_sheet_csv(resp.text)
    if not parsed:
        raise ValueError("sheet layout not recognized")
    return parsed


# ---------------------------------------------------------------------------
# 저장(변경된 경우에만 기록)
# ---------------------------------------------------------------------------

VOLATILE_KEYS = ("synced_at", "updated")


def read_existing(path):
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def content_of(obj):
    if not isinstance(obj, dict):
        return None
    return {k: v for k, v in obj.items() if k not in VOLATILE_KEYS}


def write_json(path, obj):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    os.replace(tmp, path)


def save_if_changed(filename, new_obj, stamp):
    path = DATA_DIR / filename
    existing = read_existing(path)
    if existing is not None and content_of(existing) == content_of(new_obj):
        log(f"· {filename}: 변경 없음 (그대로 유지)")
        return False
    new_obj["synced_at"] = stamp
    if filename == "sheet.json":
        new_obj["updated"] = stamp
    write_json(path, new_obj)
    log(f"· {filename}: 새 데이터 저장")
    return True


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main():
    started = time.time()
    service_key = (os.environ.get("DATA_GO_KR_SERVICE_KEY") or "").strip()
    stamp = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    changed = []

    missing_key = not service_key
    if missing_key:
        log("!! 환경변수 DATA_GO_KR_SERVICE_KEY 가 비어 있습니다. (GitHub Secrets 설정 필요)")

    # 1) 보호동물 (공고중 / 보호중)
    if service_key:
        try:
            animals = fetch_animals(service_key)
            if save_if_changed("animals.json", animals, stamp):
                changed.append("animals.json")
            c = animals["counts"]
            log(
                f"  보호동물 {animals['total']}마리 (개 {c['개']} · 고양이 {c['고양이']} · 기타 {c['기타동물']})"
            )
        except Exception as exc:  # 키/URL 이 로그에 남지 않도록 형식만 출력
            log(f"!! 보호동물 동기화 실패: {type(exc).__name__} {str(exc)[:120]}")
            if read_existing(DATA_DIR / "animals.json") is None:
                log("!! 기존 animals.json 도 없어 종료합니다.")
                return 1
    else:
        log("- 보호동물 동기화 건너뜀 (키 없음)")

    # 2) 보호종료 동물 (최근 120일, state=finish)
    if service_key:
        try:
            ended = fetch_ended(service_key)
            if save_if_changed("ended.json", ended, stamp):
                changed.append("ended.json")
            c = ended["counts"]
            log(f"  보호종료 {ended['total']}마리 (입양완료 {c['입양완료']} · 그 외 {c['보호종료']})")
        except Exception as exc:
            log(f"!! 보호종료 동기화 실패: {type(exc).__name__} {str(exc)[:120]}")

    # 3) 구글시트 현황판 (키 없이도 항상 시도)
    try:
        sheet = fetch_sheet()
        if save_if_changed("sheet.json", sheet, stamp):
            changed.append("sheet.json")
        log(f"  현황판 기준일: {sheet.get('date', '')}")
    except Exception as exc:
        log(f"!! 현황판 동기화 실패: {type(exc).__name__} {str(exc)[:120]}")

    log(
        "완료: "
        + ("변경됨 → " + ", ".join(changed) if changed else "변경된 데이터 없음")
        + f" ({time.time() - started:.1f}s)"
    )
    if missing_key:
        log("!! DATA_GO_KR_SERVICE_KEY Secrets 를 등록한 뒤 다시 실행해 주세요.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
