# -*- coding: utf-8 -*-
"""
주간 소재 수집 스크립트

트랙 결정 (모두 KST 기준)
  월요일              -> 지산 본류 3개 순환
  목요일 · 마지막 주    -> 시의회 회의록 특집
  목요일 · 분기 첫 주   -> 실거래가 분석 (1·4·7·10월 첫 목요일, 또는 REALPRICE_READY=1)
  목요일 · AUCTION_READY=1 -> 경매 취득
  목요일 · 그 외        -> 지역 현안 아젠다 순환

지역 현안은 data/local_agenda.csv 의 활성 안건을 id 순으로 돌린다.
진전이 없는 안건은 건너뛰고 다음 안건으로 넘어간다.
"""
import os
import csv
import json
import re
import urllib.request
import urllib.parse
import urllib.error
import datetime
import xml.etree.ElementTree as ET

NAVER_ID = os.environ["NAVER_CLIENT_ID"]
NAVER_SECRET = os.environ["NAVER_CLIENT_SECRET"]

KST = datetime.timezone(datetime.timedelta(hours=9))


def today_kst():
    """GitHub 러너는 UTC로 돈다. 날짜가 걸린 곳은 전부 이 함수를 쓴다."""
    return datetime.datetime.now(KST).date()


# ── 월요일: 3개 순환 (독자 여정 순서) ──
# 카테고리마다 6개씩 둔다. 3개였을 때는 무슨 규칙을 얹어도
# 순환 아니면 고착, 둘 중 하나밖에 안 됐다.
# 점수 상위 4개만 후보로 쓰므로 하위 2개는 점수가 올라야 들어온다.
#
# 2026-12-17 개편 — 전부 '동탄 + 정보 속성' 꼴로 바꿨다.
# 네이버 AI 브리핑 점검(12/17, 모바일·로그아웃) 결과:
#   - '동탄 지식산업센터 + 임대·매매·추천·시세·공실' 5개는 브리핑이 안 뜬다
#     (매물을 찾는 검색이라 플레이스·광고 지면이 답을 대신한다)
#   - '동탄 지식산업센터 전용률' 처럼 동탄 뒤에 속성·개념이 오면 뜬다
#   - 우리 글은 블로그 영역 1·2위인 검색어에서만 인용됐다
#     (동탄 전용률, 동탄 실거래가 전월세). 5·6위, 1페이지 밖은 인용 0
#   - '지식산업센터 취득세·대출 한도·입주 가능 업종' 같은 전국 키워드는
#     타 지역 중개사무소가 차지하고 있어 우리 글이 1페이지에 없다
# 그래서 경쟁이 적어 1위를 잡을 수 있는 '동탄 + 속성' 자리를 노린다.
# '매매', '시세' 같은 거래 낱말은 '주의사항', '확인 방법' 을 붙여 정보형으로 돌렸다.
# 2026-12-17 2회차 점검(위 18개)으로 다시 고쳤다:
#   - 브리핑 O 12개 중 10개에 우리 글이 인용됐다. 동탄+속성 자리는 경쟁이 적어
#     3·4위여도 인용된다 → 방향은 맞다
#   - '동탄 + 세금'(취득세 감면 조건·재산세·부가세 환급·양도세·임대사업자 세금)은
#     5개 모두 브리핑이 없다. 세금은 지역과 무관한 전국 규칙이라 동탄을 붙이면
#     브리핑이 안 만들어지는 것으로 보인다. 반대로 전국 세금 키워드는 1회차에서
#     전부 브리핑 O 였고, '지식산업센터 취득세'는 1페이지 블로그가 3개뿐이었다
#     → 세금은 동탄을 빼고 전국 키워드로 간다
#   - '지원시설'도 브리핑 X → 뺐다
#   - 이미 블로그 1위 + 인용 O 인 키워드(오피스텔 차이·실거래가 확인 방법·전용률·
#     매매 주의사항·분양권 전매)는 뺐다. 같은 자리에 또 쓰면 우리 글끼리 겹친다
#   - 브리핑 O 인데 우리 글이 1페이지에 없는 '입주 조건'·'비상주사무실 차이'는
#     가장 먼저 노릴 자리라 남겼다
# ※ 표시가 붙은 것은 아직 브리핑 여부를 확인하지 않았다 — 3회차 점검으로 확인.
#   전국 세금 키워드는 블로그 수가 많아 '기회' 점수가 낮게 나와 후보 풀(상위 4)에서
#   밀릴 수 있다. 한 달 돌려 보고 한 번도 안 뽑히면 다시 손본다.
CATEGORIES = {
    "개념_자격": [
        "동탄 지식산업센터 입주 조건",
        "동탄 지식산업센터 비상주사무실 차이",
        "동탄 지식산업센터 입주 가능 업종",
        "동탄 지식산업센터 고르는 법",
        "동탄 지식산업센터 입주 절차",        # ※
        "동탄 지식산업센터 매수 임차 차이",    # ※
    ],
    "세금_정책": [
        "동탄 지식산업센터 대출 한도",
        "지식산업센터 취득세",
        "지식산업센터 재산세",
        "지식산업센터 취득세 감면 조건",
        "지식산업센터 부가세 환급",          # ※
        "지식산업센터 임대사업자 세금",       # ※
    ],
    "물건_검증": [
        "동탄 지식산업센터 등기부 확인",
        "동탄 지식산업센터 관리비",
        "동탄 지식산업센터 건축물대장 확인",  # ※ (층고는 실측 자료가 없어 시설_설비와 같은 이유로 뺌)
        "동탄 지식산업센터 공실률",          # ※
        "동탄 지식산업센터 경매 주의사항",    # ※
        "동탄 지식산업센터 임대 계약 주의사항",  # ※
    ],
}
CATEGORY_NAMES = {
    "개념_자격": "개념·입주자격",
    "세금_정책": "세금·정책",
    "물건_검증": "물건 검증",
}
ROTATION = ["개념_자격", "세금_정책", "물건_검증"]
# 재료 부족으로 잠시 뺀 것들. 나중에 되살릴 때 참고용으로 남겨둔다.
#   "시설_설비": 단지별 층고·하중·전력 실측 자료가 있어야 쓸 수 있다
#   "거래_실행": 계약·대출 실무 경험이 쌓인 뒤에 넣는다

REALPRICE_KEYWORDS = ["동탄 지식산업센터 시세", "동탄 상가 시세", "동탄 지식산업센터 매매"]
AUCTION_KEYWORDS = ["지식산업센터 경매", "동탄 공장 경매", "상가 경매 권리분석"]
COUNCIL_KEYWORDS = ["화성시의회", "화성시 예산", "동탄 개발 현안"]

# 아젠다를 한 건도 못 고를 때만 쓰는 최후 보루
LOCAL_FALLBACK_KEYWORDS = ["동탄 개발 호재", "동탄 반도체", "동탄 교통 개발"]

AGENDA_CSV = os.path.join("data", "local_agenda.csv")

# 시험 실행. 안건을 소모하지 않고 발행 기록도 남기지 않는다.
DRY_RUN = os.environ.get("DRY_RUN") == "1"
NOTICE_CSV = os.path.join("data", "hscity_notices.csv")
PLAN_CSV = os.path.join("data", "plan_projects.csv")
STATE_DIR = "state"
ROTATION_STATE_FILE = os.path.join(STATE_DIR, "rotation_index.txt")
KEYWORD_HISTORY_FILE = os.path.join(STATE_DIR, "keyword_history.json")

KEYWORD_POOL = 4        # 점수 상위 몇 개까지 후보로 볼 것인가 (품질 하한선)
KEYWORD_COOLDOWN = 2    # 최근 몇 번 쓴 것을 뺄 것인가 (같은 카테고리 기준)

# 1위의 기회가 2위의 이 배수를 넘으면 쿨다운을 건너뛴다.
#
# 쿨다운이 두 주 연속 가장 좋은 재료를 밀어냈다.
#   2026-10-26  기회 15.9배를 버리고 0.3배를 골랐다
#   2026-11-02  기회 40.1배를 버리고 11.5배를 골랐다
#
# 쿨다운의 전제는 '같은 키워드 = 같은 글' 이다. 그런데 2026-10-26 에
# 산출물 유형을 5개에서 8개로 늘리고 제목 틀 반복을 다섯 겹으로
# 막으면서 그 전제가 약해졌다. 같은 키워드로도 다른 글이 나온다.
# 전제가 흔들렸으면 그 위에 선 장치도 손봐야 한다.
#
# 다만 쿨다운을 없애지는 않는다. 고착은 여전히 나쁘다.
# **압도적일 때만** 비껴간다.
# 2위 기회가 0이면 배수를 정할 수 없으니 이때는 비껴가지 않는다.
DOMINANT_RATIO = 2.0
AGENDA_STATE_FILE = os.path.join(STATE_DIR, "agenda_last_id.txt")

FRESH_DAYS = 14        # 최근진전일이 이 안이면 '진전 있음'
NEW_GRACE_DAYS = 30    # 추가된 지 이 안이면 신선도 판정 면제
NEWS_DAYS = 14         # 구글 뉴스를 이 기간만 센다
NOTICE_DAYS = 1825     # 고시는 연표 재료다. 시작점이 있어야 흐름이 보인다

# 글 한 편을 세우는 데 필요한 최소 재료 수.
# 2026-10-08: 같은 날 올라온 원공고·정정공고 한 쌍(실질 1건)으로
# '동탄 상권 변화' 글이 나왔다. 분량을 채우려고 법 조문을 길게 인용하고
# 무관한 지역화폐 예산 이야기까지 끌어왔다.
# 재료가 모자라면 글이 커지는 게 아니라 채우기로 흐른다.
MIN_MATERIAL = 2
                       # 백필이 부서별로 몇 년치를 가져오므로 넓게 잡는다
NOTICE_LIMIT = 10      # 한 현안에 붙일 고시 최대 건수
PLAN_LIMIT = 6        # 한 현안에 붙일 재정계획 사업 최대 건수


# ─────────────────────────────────────────────
# 네이버 API
# ─────────────────────────────────────────────

def naver_search_total(endpoint, query, timeout=15):
    """네이버 검색 API(블로그/카페 등)에서 검색결과 총 건수(total)를 가져온다."""
    url = "https://naverapihub.apigw.ntruss.com/search/v1/" + endpoint + "?" + urllib.parse.urlencode(
        {"query": query, "display": 1}
    )
    req = urllib.request.Request(
        url,
        headers={
            "X-NCP-APIGW-API-KEY-ID": NAVER_ID,
            "X-NCP-APIGW-API-KEY": NAVER_SECRET,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            data = json.load(res)
        return int(data.get("total", 0))
    except Exception as e:
        print("검색 API 오류(" + endpoint + ", " + query + "): " + str(e))
        return 0


def naver_trend_ratio(keyword, start, end, timeout=15):
    """네이버 데이터랩 검색어 트렌드에서 가장 최근 구간의 상대 지수(ratio)를 가져온다."""
    url = "https://naverapihub.apigw.ntruss.com/search-trend/v1/search"
    body = json.dumps(
        {
            "startDate": start,
            "endDate": end,
            "timeUnit": "week",
            "keywordGroups": [{"groupName": keyword, "keywords": [keyword]}],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={
            "X-NCP-APIGW-API-KEY-ID": NAVER_ID,
            "X-NCP-APIGW-API-KEY": NAVER_SECRET,
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            data = json.load(res)
        results = data.get("results", [])
        if results and results[0].get("data"):
            return float(results[0]["data"][-1]["ratio"])
        return 0.0
    except Exception as e:
        print("데이터랩 API 오류(" + keyword + "): " + str(e))
        return 0.0


# ─────────────────────────────────────────────
# 구글 뉴스 — 신선도 판정 재료
# ─────────────────────────────────────────────
# 네이버 뉴스 API는 별도 신청 대상이라 401이 난다. 구글 뉴스 RSS로 간다.
# 러너에서는 User-Agent가 없으면 접근이 거부된다.

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"


# 이 블로그는 동탄·화성 지역 블로그다. 지역이 안 걸린 기사는
# 아무리 많아도 이 현안의 재료가 아니다.
#
# 2026-10-22: A002 고려대병원 키워드에 '고려대' 가 한 낱말로 들어 있어
# 대학 발전기금·연구성과 기사가 90건 잡혔고, 그 90건이 진전 판정과
# 재료 하한선(MIN_MATERIAL=2)을 통째로 뚫었다. 세기만 하고 무엇을
# 세는지 안 봤다. 9월에 A007 이 '공동주택' 으로 승강기 교체 고시를
# 끌어온 것과 같은 함정이다.
REGION_WORDS = ("동탄", "화성", "병점", "오산", "용인", "수원", "기흥")


def news_is_ours(title, row):
    """뉴스 제목이 이 현안의 것인가.

    제목에 지역이 들어 있거나, 현안명이 통째로 들어 있으면 센다.
    둘 다 아니면 같은 낱말이 우연히 걸린 것으로 본다.
    """
    t = str(title)
    if any(w in t for w in REGION_WORDS):
        return True
    name = (row.get("현안명") or "").strip()
    return bool(name) and len(name) >= 3 and name in t


def google_news_items(query, days=NEWS_DAYS, timeout=20):
    """최근 days일 안의 구글 뉴스 항목 [(날짜, 제목)]을 돌려준다."""
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": query, "hl": "ko", "gl": "KR", "ceid": "KR:ko"}
    )
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw = res.read()
    except Exception as e:
        print("구글 뉴스 오류(" + query + "): " + str(e))
        return []

    cutoff = today_kst() - datetime.timedelta(days=days)
    out = []
    try:
        root = ET.fromstring(raw)
    except Exception as e:
        print("구글 뉴스 파싱 실패: " + str(e))
        return []

    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        d = parse_rss_date(pub)
        if d and d >= cutoff:
            out.append((d.isoformat(), title))
    return out


def parse_rss_date(s):
    """'Mon, 14 Sep 2026 07:00:00 GMT' 형태를 date로. 실패하면 None."""
    if not s:
        return None
    try:
        dt = datetime.datetime.strptime(s[:25].strip(), "%a, %d %b %Y %H:%M:%S")
        return dt.date()
    except Exception:
        return None


# ─────────────────────────────────────────────
# 월요일 순환
# ─────────────────────────────────────────────

def next_rotation_index():
    """월요일마다 1씩 증가하는 카운터. 다음 카테고리로 넘어가게 한다."""
    idx = 0
    if os.path.exists(ROTATION_STATE_FILE):
        with open(ROTATION_STATE_FILE, "r", encoding="utf-8") as f:
            content = f.read().strip()
            idx = int(content) if content else 0
    idx = idx % len(ROTATION)
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(ROTATION_STATE_FILE, "w", encoding="utf-8") as f:
        f.write(str((idx + 1) % len(ROTATION)))
    return idx


# ─────────────────────────────────────────────
# 지역 현안 아젠다
# ─────────────────────────────────────────────

def load_agenda():
    """local_agenda.csv 의 활성 안건을 id 순으로 돌려준다."""
    if not os.path.exists(AGENDA_CSV):
        print("아젠다 파일 없음: " + AGENDA_CSV)
        return []
    rows = []
    with open(AGENDA_CSV, "r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if (r.get("상태") or "활성").strip() != "활성":
                continue
            if not (r.get("id") or "").strip():
                continue
            rows.append(r)
    rows.sort(key=lambda r: r["id"])
    return rows


def read_last_agenda_id():
    if not os.path.exists(AGENDA_STATE_FILE):
        return ""
    with open(AGENDA_STATE_FILE, "r", encoding="utf-8") as f:
        return f.read().strip()


def write_last_agenda_id(agenda_id):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(AGENDA_STATE_FILE, "w", encoding="utf-8") as f:
        f.write(agenda_id)


def days_since(datestr):
    """ISO 날짜 문자열에서 오늘까지 며칠. 비었거나 깨졌으면 None."""
    s = (datestr or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return None
    try:
        return (today_kst() - datetime.date.fromisoformat(s)).days
    except Exception:
        return None


def agenda_queries(row, limit=2):
    """신선도 판정에 쓸 검색어. 현안명 + 키워드 앞쪽 몇 개."""
    qs = [(row.get("현안명") or "").strip()]
    for k in (row.get("키워드") or "").split("|"):
        k = k.strip()
        if k and k not in qs:
            qs.append(k)
    return [q for q in qs if q][:limit]


def check_freshness(row):
    """(진전 있음?, 사유, 뉴스목록) 을 돌려준다."""
    aid = row["id"]
    name = (row.get("현안명") or "").strip()

    # 1) 새로 들어온 안건은 첫 한 바퀴를 보장한다.
    #    고시도 회의록도 뉴스도 없는 상태로 들어오므로,
    #    면제가 없으면 추가되자마자 영원히 건너뛰게 된다.
    added = days_since(row.get("추가일"))
    if added is not None and added <= NEW_GRACE_DAYS:
        return True, "신규 안건 (추가 {}일 경과)".format(added), []

    # 2) 고시·회의록이 갱신해 둔 최근진전일
    prog = days_since(row.get("최근진전일"))
    if prog is not None and prog <= FRESH_DAYS:
        return True, "최근진전일 {}일 전".format(prog), []

    # 3) 뉴스
    news = []
    for q in agenda_queries(row):
        news += google_news_items(q)
    # 제목 중복 제거
    seen, uniq = set(), []
    for d, t in news:
        if t not in seen:
            seen.add(t)
            uniq.append((d, t))

    # 지역이 안 걸린 기사는 뺀다. 넓은 키워드가 끌어온 남의 기사다.
    ours = [(d, t) for d, t in uniq if news_is_ours(t, row)]
    dropped = len(uniq) - len(ours)
    if dropped:
        print("  뉴스 {}건 중 {}건은 지역 무관으로 제외 ({} 기준)".format(
            len(uniq), dropped, "·".join(REGION_WORDS[:3]) + " 등"))
        if not ours:
            print("  ※ 키워드가 너무 넓을 수 있습니다 — local_agenda.csv "
                  "의 '{}' 키워드를 확인하세요".format(aid))

    if ours:
        return True, "최근 {}일 뉴스 {}건".format(NEWS_DAYS, len(ours)), ours

    return False, "진전 없음 (최근진전일 {}일 전, 뉴스 0건)".format(
        prog if prog is not None else "?"), []


def count_material(row, news=None):
    """이 현안으로 글 한 편을 세울 재료가 몇 건인가.

    진전 판정(check_freshness)과는 다른 질문이다. 진전은 '움직였나',
    재료는 '쓸 것이 있나' 를 본다. 고시 한 건이 새로 올라오면 진전은
    있지만 글 한 편은 안 된다.

    같은 날 같은 부서가 올린 것은 한 건으로 센다. 원공고와 정정공고가
    따로 세어지면 '고시 2건' 으로 보여 재료가 있는 것처럼 된다.
    """
    notices = load_notices(row)
    uniq = {(n.get("date", ""), n.get("dept", "")) for n in notices}
    return len(uniq) + len(load_plans(row)) + len(news or [])


def odd_materials(row, titles):
    """현안명 낱말이 하나도 없는 재료를 골라낸다.

    키워드가 넓으면 남의 사업이 재료로 들어온다. 걸러내지는 않는다
    — 제목 표기가 달라서 안 걸리는 경우도 있어 지우면 손해다.
    대신 눈에 띄게 적어 사람이 보고 판단하게 한다.

    2026-10-22: A004 GTX-A 가 키워드 'GTX|광역급행' 으로
    「수도권광역급행철도 C노선」 공고를 물어왔고, 그 공고가
    최근진전일까지 만들어 '6일 전 진전' 으로 둔갑했다.
    GTX-B 분담금도 재정계획에 섞여 들어왔다.
    """
    words = [w for w in (row.get("현안명") or "").split() if len(w) >= 2]
    if not words:
        return []
    return [t for t in titles if not any(w in str(t) for w in words)]


def pick_agenda():
    """마지막으로 다룬 안건 다음부터 돌며, 진전이 있고 재료가 있는 첫 안건.

    진전만 보고 고르면 고시 한 건짜리 사안이 뽑힌다. 그 상태로 글을
    쓰면 분량을 채우려고 무관한 재료가 섞인다(2026-10-08).
    그래서 재료 수를 함께 보고, 모자라면 다음 안건으로 넘긴다.

    한 바퀴를 다 돌아도 없으면 재료가 가장 많은 안건을, 그것도 없으면
    '가장 오래 안 다룬 안건' 을 쓴다. 발행을 거르지는 않되,
    재료가 적다는 사실은 로그와 collection_result 로 아래 단계에 넘긴다.
    """
    rows = load_agenda()
    if not rows:
        return None, [], "아젠다 없음"

    last = read_last_agenda_id()
    ids = [r["id"] for r in rows]
    start = (ids.index(last) + 1) if last in ids else 0
    order = rows[start:] + rows[:start]

    log = []
    thin = []          # 진전은 있으나 재료가 모자란 안건
    for r in order:
        ok, why, news = check_freshness(r)
        if not ok:
            log.append("× {} — {}".format(r["id"], why))
            continue
        mat = count_material(r, news)
        if mat < MIN_MATERIAL:
            log.append("△ {} — {} · 재료 {}건 (최소 {}건) → 건너뜀".format(
                r["id"], why, mat, MIN_MATERIAL))
            r["_news"] = news
            r["_why"] = why
            r["_material"] = mat
            thin.append(r)
            continue
        log.append("○ {} — {} · 재료 {}건".format(r["id"], why, mat))
        r["_news"] = news
        r["_why"] = why
        r["_material"] = mat
        return r, log, why

    # 재료가 충분한 안건이 없다. 그중 재료가 가장 많은 것을 쓴다.
    if thin:
        pick = max(thin, key=lambda r: r.get("_material", 0))
        pick["_why"] = "{} (재료 {}건 — 최소 {}건에 못 미침)".format(
            pick["_why"], pick.get("_material", 0), MIN_MATERIAL)
        log.append("! 재료 충분한 안건 없음 → {} 선택 (재료 {}건)".format(
            pick["id"], pick.get("_material", 0)))
        return pick, log, pick["_why"]

    # 전부 스킵됨 — 마지막발행일이 가장 오래된 것을 고른다
    def last_pub_key(r):
        s = (r.get("마지막발행일") or "").strip()
        return s if re.match(r"^\d{4}-\d{2}-\d{2}$", s) else "0000-00-00"

    pick = sorted(rows, key=last_pub_key)[0]
    pick["_news"] = []
    pick["_material"] = count_material(pick)
    pick["_why"] = "전 안건 진전 없음 — 가장 오래 안 다룬 안건 선택 (재료 {}건)".format(
        pick["_material"])
    log.append("! 전부 스킵 → {} 강제 선택 (재료 {}건)".format(
        pick["id"], pick["_material"]))
    return pick, log, pick["_why"]


def to_eok(value, unit):
    """금액을 억원으로 통일한다.

    파일마다 단위가 다르다. 경기도는 억원, 화성시는 백만원이다.
    그대로 넘기면 "1,070,101" 이 1조인지 107만원인지 모델이 헷갈린다.
    억원 하나로 맞춰서 넘긴다.
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    u = (unit or "").strip()
    if u == "백만원":
        return v / 100.0
    if u == "천원":
        return v / 100000.0
    if u == "원":
        return v / 100000000.0
    return v            # 억원이거나 모름 — 그대로 둔다


def fmt_eok(v):
    if v is None:
        return "?"
    if v < 0.005:
        return "0"
    if v >= 10000:
        return "{:,.0f}억(약 {:.1f}조)".format(v, v / 10000)
    if v >= 1:
        return "{:,.0f}억".format(v)
    return "{:.2f}억".format(v)


def load_plans(agenda_row):
    """이 현안에 걸린 중기지방재정계획 사업을 돌려준다.

    고시는 '결정했다'를, 회의록은 '논의 중이다'를 알려준다.
    재정계획은 그 둘에 없는 것을 알려준다 — 언제 얼마를 쓸 계획인가.
    집행 진도(기투자/총사업비)와 연도별 배정이 여기서만 나온다.

    단위가 파일마다 달라 억원으로 통일해서 넘긴다.
    """
    if not os.path.exists(PLAN_CSV):
        return []
    name = (agenda_row.get("현안명") or "").strip()
    words = [w.strip() for w in (agenda_row.get("키워드") or "").split("|")
             if w.strip()]
    if not words:
        return []

    out = []
    with open(PLAN_CSV, "r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            title = r.get("사업명") or ""
            desc = r.get("사업개요") or ""
            # 사업명에 걸린 것이 개요에만 걸린 것보다 확실하다.
            # "공동주택" 한 낱말로 음식물쓰레기 종량제가 걸리는 일이 있어
            # 점수를 매겨 정렬하고, 최종 판단은 프롬프트에 맡긴다.
            score = 0
            for w in words:
                if w in title:
                    score += 3
                elif w in desc:
                    score += 1
            if score == 0:
                continue
            unit = r.get("단위", "")
            try:
                y0 = int(r.get("기준연도") or 0)
            except ValueError:
                y0 = 0
            years = []
            for k in range(1, 6):
                v = to_eok(r.get("y%d" % k), unit)
                if v is not None:
                    years.append((y0 + k - 1 if y0 else k, v))
            out.append({
                "점수": score,
                "출처": r.get("계획명", "") or r.get("출처", ""),
                "계획기간": r.get("계획기간", ""),
                "사업명": r.get("사업명", ""),
                "사업개요": r.get("사업개요", ""),
                "총사업비": to_eok(r.get("총사업비"), unit),
                "기투자": to_eok(r.get("기투자"), unit),
                "향후": to_eok(r.get("향후"), unit),
                "연도별": years,
            })

    # 확실한 것부터, 같으면 규모가 큰 것부터.
    # 작은 부대사업보다 본 사업이 먼저 보여야 한다.
    out.sort(key=lambda r: (-r["점수"], -(r["총사업비"] or 0)))
    return out[:PLAN_LIMIT]


def load_notices(agenda_row):
    """이 현안에 걸린 화성시 고시를 공고일 순으로 돌려준다.

    고시는 기사보다 먼저 나오고 행정 절차가 제목에 그대로 드러난다.
    한 현안의 고시를 시간순으로 늘어놓으면 그 자체가 연표가 된다.
    지역 개발 글의 '지금까지의 흐름' 섹션 재료가 바로 이것이다.
    """
    if not os.path.exists(NOTICE_CSV):
        return []
    name = (agenda_row.get("현안명") or "").strip()
    words = [w.strip() for w in (agenda_row.get("키워드") or "").split("|")
             if w.strip()]
    cutoff = (today_kst() - datetime.timedelta(days=NOTICE_DAYS)).isoformat()

    # 현안명에 지역이 박혀 있으면 그 지역 고시만 쓴다.
    # "동탄 주택공급" 인데 남양뉴타운 고시가 재료로 들어가면
    # 글이 통째로 어긋난다. collect_hscity 가 붙여둔 동탄관련 열을 쓴다.
    dongtan_only = any(w in name for w in ("동탄", "장지동", "영천동", "오산동"))

    out = []
    with open(NOTICE_CSV, "r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            date = (r.get("공고일자") or "").strip()
            if date < cutoff:
                continue
            title = (r.get("제목") or "").strip()
            # collect_hscity 가 이미 붙여둔 현안 표시를 우선 믿고,
            # 없으면 키워드로 직접 대조한다.
            tagged = name and name in (r.get("현안") or "")
            if not (tagged or any(w in title for w in words)):
                continue
            if dongtan_only and (r.get("동탄관련") or "").strip() != "O":
                continue
            out.append({
                "date": date,
                "title": title,
                "dept": (r.get("부서") or "").strip(),
                "board": (r.get("게시판") or "").strip(),
                "link": (r.get("링크") or "").strip(),
            })

    out.sort(key=lambda r: r["date"])
    if dongtan_only:
        print("  고시 지역 필터: 동탄권만 ({}건)".format(len(out)))
    if len(out) <= NOTICE_LIMIT:
        return out
    # 너무 많으면 최신 쪽을 남기되 가장 오래된 하나는 지킨다.
    # 그것이 이 현안이 언제 시작됐는지를 보여주는 기준점이다.
    return [out[0]] + out[-(NOTICE_LIMIT - 1):]


def mark_published(agenda_id):
    """마지막발행일을 오늘로 갱신한다. 다른 열은 건드리지 않는다."""
    if not os.path.exists(AGENDA_CSV):
        return
    with open(AGENDA_CSV, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        rows = list(reader)
    for r in rows:
        if r.get("id") == agenda_id:
            r["마지막발행일"] = today_kst().isoformat()
    with open(AGENDA_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


# ─────────────────────────────────────────────
# 트랙 결정
# ─────────────────────────────────────────────

def is_last_thursday(d):
    return d.weekday() == 3 and (d + datetime.timedelta(days=7)).month != d.month


def is_quarter_first_thursday(d):
    """1·4·7·10월의 첫 목요일인지."""
    return d.weekday() == 3 and d.month in (1, 4, 7, 10) and d.day <= 7


def pick_track(today=None):
    """(트랙, 카테고리키, 표시명, 키워드목록, 인덱스)을 돌려준다.

    우선순위가 중요하다. 마지막 목요일이 분기 첫 목요일과 겹칠 일은 없지만,
    경매 수동 스위치가 켜진 채로 마지막 주가 오면 회의록이 밀린다.
    회의록을 가장 위에 둔다. 월 1회뿐이라 밀리면 한 달을 통째로 놓친다.
    """
    if today is None:
        today = today_kst()

    # 수동 시험용. 마지막 목요일을 기다리지 않고 회의록 특집을 돌려본다.
    # 월요일 분기보다 앞에 둬야 순환 카운터가 안 움직인다.
    if os.environ.get("COUNCIL_READY") == "1":
        return "council", "시의회특집", "시의회 회의록 특집", COUNCIL_KEYWORDS, 0

    if today.weekday() == 0:                      # 월요일
        idx = next_rotation_index()
        key = ROTATION[idx]
        return "jisik", key, CATEGORY_NAMES[key], CATEGORIES[key], idx

    week_of_month = (today.day - 1) // 7 + 1

    if is_last_thursday(today):
        return "council", "시의회특집", "시의회 회의록 특집", COUNCIL_KEYWORDS, week_of_month

    if is_quarter_first_thursday(today) or os.environ.get("REALPRICE_READY") == "1":
        return "realprice", "실거래분석", "실거래가 분석", REALPRICE_KEYWORDS, week_of_month

    if os.environ.get("AUCTION_READY") == "1":
        return "auction", "경매취득", "경매 취득", AUCTION_KEYWORDS, week_of_month

    return "local", "지역이슈", "동탄 지역 개발 이슈", None, week_of_month


# ─────────────────────────────────────────────
# 본체
# ─────────────────────────────────────────────

def score_keywords(keywords, start, end):
    """점수는 '관심도'가 아니라 '기회'를 잰다.

    예전 공식은 블로그 건수가 많을수록 점수가 올라갔다. 그런데
    블로그 글이 많다는 것은 경쟁이 심하다는 뜻이지 관심이 높다는 뜻이 아니다.
    트렌드지수가 0으로 나오는 키워드가 많아(데이터랩이 검색량 부족 시 0 반환)
    점수가 사실상 문서 수로만 결정됐고, 가장 포화된 키워드가 1위로 올라왔다.
    경쟁 낮은 롱테일을 노린다는 전략과 정반대였다.

    2026-09-21 실측이 그 증거다.
        등기부 확인    블로그 40,417  카페  88,225   옛 점수 0.39  (1위)
        전용률        블로그 11,484  카페 196,290   옛 점수 0.284
        실거래가      블로그  4,663  카페 197,086   옛 점수 0.235 (꼴찌)

    카페는 질문이 쌓이는 곳이고 블로그는 답이 쌓이는 곳이다.
    그 비율이 높을수록 '묻는 사람은 많은데 답한 글은 적은' 자리다.
    실거래가는 질문이 답의 42배인데 점수는 꼴찌였다.

    트렌드는 0이 흔해서 주 신호로 못 쓴다. 있을 때만 가산한다.
    """
    rows = []
    for kw in keywords:
        blog = naver_search_total("blog", kw)
        cafe = naver_search_total("cafearticle", kw)
        rows.append({
            "keyword": kw,
            "blog": blog,
            "cafe": cafe,
            "trend": naver_trend_ratio(kw, start, end),
            "기회": round(cafe / max(blog, 1), 1),   # 질문 ÷ 답
        })
    max_ratio = max((r["기회"] for r in rows), default=0) or 1
    max_trend = max((r["trend"] for r in rows), default=0) or 1
    for r in rows:
        r["score"] = round(
            (r["기회"] / max_ratio) * 0.6
            + (r["trend"] / max_trend) * 0.4, 3)
    rows.sort(key=lambda x: x["score"], reverse=True)
    return rows


def load_keyword_history():
    if not os.path.exists(KEYWORD_HISTORY_FILE):
        return {}
    try:
        with open(KEYWORD_HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception as e:
        print("키워드 이력을 못 읽었습니다: {}".format(e))
        return {}


def remember_keyword(category, keyword, keep=8):
    """카테고리별로 최근 쓴 키워드를 앞에서부터 쌓는다.

    주 단위가 아니라 '그 카테고리를 몇 번 방문했는지'로 센다.
    같은 카테고리가 3주에 한 번 오므로 주로 세면 쿨다운이 무의미해진다.
    """
    hist = load_keyword_history()
    used = [k for k in hist.get(category, []) if k != keyword]
    hist[category] = ([keyword] + used)[:keep]
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(KEYWORD_HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=2)


# 키워드마다 붙는 공통어. 알맹이를 가릴 때 빼고 본다.
# 2026-12-17: 질문형 꼬리말(확인·방법·조건·차이·주의사항·고르는 법)도 뺀다.
# 키워드를 '동탄 + 속성' 꼴로 바꾸며 꼬리말이 여러 키워드에 붙었다.
# 빼지 않으면 '등기부 확인' 을 쓴 뒤 '실거래가 확인 방법' 이 '확인' 하나로
# 겹침 판정을 받아, 주제가 다른데도 밀린다.
COMMON_WORDS = {"지식산업센터", "지산", "아파트형공장", "동탄",
                "확인", "방법", "조건", "차이", "주의사항", "고르는", "법"}


def core_words(keyword):
    """키워드에서 공통어를 뺀 알맹이 낱말 묶음.

    "지식산업센터 취득세 감면" -> {취득세, 감면}
    "동탄 지식산업센터 취득세"   -> {취득세}
    둘은 알맹이가 겹치므로 사실상 같은 주제다.
    """
    return {w for w in str(keyword).split() if w not in COMMON_WORDS}


def pick_keyword(rows, category):
    """점수 상위 풀에서 최근 쓴 것을 뺀 뒤 1위를 고른다.

    풀(상위 4개)은 품질 하한선이다. 순환만 하면 기회가 없는 키워드도
    차례가 되면 그대로 나간다.
    쿨다운(최근 2회 제외)은 고착 방지다. 점수 1위만 보면 같은 키워드가
    계속 뽑혀 소재가 굳는다 — 지역 트랙이 '동탄 서울'로 네 번 연속
    나갔던 것이 그 예다.

    반환  (고른 행, 후보 풀, 제외된 최근 목록, 고른 사유, {키워드: 밀린 사유})

    밀린 사유를 함께 돌려주는 것은 로그 때문이다. 예전에는 1위가
    왜 빠졌는지 알림만 보고는 알 수 없었다. 기호가 '-' 로만 찍혔고
    범례에 그 기호가 없었다 (2026-10-26·11-02 두 번 겪음).
    """
    pool = rows[:KEYWORD_POOL] or rows
    recent = load_keyword_history().get(category, [])[:KEYWORD_COOLDOWN]
    blocked = {}

    # ── 압도적인 1위는 쿨다운을 건너뛴다 ──
    if len(pool) >= 2:
        top, second = pool[0].get("기회", 0), pool[1].get("기회", 0)
        if second > 0 and top >= second * DOMINANT_RATIO:
            return (pool[0], pool, recent,
                    "1위 기회가 2위의 {}배 — 쿨다운을 건너뜀".format(
                        round(top / second, 1)),
                    blocked)

    fresh = []
    for r in pool:
        if r["keyword"] in recent:
            blocked[r["keyword"]] = "최근 사용"
        else:
            fresh.append(r)
    if not fresh:          # 풀이 쿨다운보다 작으면 다 빠질 수 있다
        fresh, blocked = pool, {}

    # 이름만 다르고 주제가 같은 키워드를 거른다.
    # 세금_정책 후보 6개 중 2개가 취득세라, 쿨다운이 글자가 같은 하나를
    # 빼도 나머지 하나가 뽑혀 '또 취득세' 가 된다 (2026-10-19).
    used = set()
    for k in recent:
        used |= core_words(k)
    if used:
        other, overlap = [], {}
        for r in fresh:
            hit = core_words(r["keyword"]) & used
            if hit:
                overlap[r["keyword"]] = "낱말 겹침 ({})".format(
                    ", ".join(sorted(hit)))
            else:
                other.append(r)
        if other:          # 다 겹치면 어쩔 수 없이 원래대로 간다
            fresh = other
            blocked.update(overlap)

    return fresh[0], pool, recent, "", blocked


def main():
    track, category, category_display, keywords, idx = pick_track()

    end = today_kst()
    start = end - datetime.timedelta(days=28)

    agenda = None
    skip_log = []

    if track == "local":
        # 소재를 키워드가 아니라 현안에서 고른다.
        # 키워드 점수로 고르면 같은 키워드가 계속 1등이라 소재가 고착된다.
        agenda, skip_log, why = pick_agenda()
        if agenda is None:
            print("아젠다를 못 읽어 기본 키워드로 돌립니다.")
            keywords = LOCAL_FALLBACK_KEYWORDS
        else:
            keywords = agenda_queries(agenda, limit=3) or LOCAL_FALLBACK_KEYWORDS
            print("선정 현안: {} {} — {}".format(agenda["id"], agenda["현안명"], why))

    rows = score_keywords(keywords, start.isoformat(), end.isoformat())

    pick_note = ""
    blocked, trend_note = {}, ""
    if track == "local" and agenda is not None:
        # 현안명이 곧 소재다. 점수와 무관하게 고정한다.
        top_keyword = agenda["현안명"]
    else:
        chosen, pool, recent, why, blocked = pick_keyword(rows, category)
        top_keyword = chosen["keyword"]
        remember_keyword(category, top_keyword)
        pick_note = why or "상위 {}개 중 선택 · 최근 {}개 제외".format(
            len(pool), len(recent))
        print("선정: {} ({})".format(top_keyword, pick_note))
        if recent:
            print("  최근 사용: " + ", ".join(recent))
        for k, v in blocked.items():
            print("  밀림: {} — {}".format(k, v))

        # 트렌드가 전부 0이면 점수의 40% 가 통째로 죽은 것이다.
        # '동탄' 이 붙은 긴 키워드는 데이터랩이 검색량 부족으로 0을
        # 돌려줘서, 물건 검증 카테고리는 늘 이렇게 된다 (2026-11-02).
        # 설계는 두 축인데 실제로는 한 축으로 돈다. 알고 쓰는 것과
        # 모르고 쓰는 것은 다르므로 로그에 남긴다.
        if rows and not any(r.get("trend") for r in rows):
            trend_note = ("⚠ 트렌드가 전부 0 — 점수의 40%가 빠지고 "
                          "기회만으로 정해졌습니다")
            print("  " + trend_note)

    result = {
        "week_index": idx,
        "track": track,
        "category": category,
        "category_display": category_display,
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "rows": rows,
        "top_keyword": top_keyword,
    }

    if agenda is not None:
        result["agenda"] = {
            "id": agenda["id"],
            "현안명": agenda.get("현안명", ""),
            "분류": agenda.get("분류", ""),
            "단계": agenda.get("단계", ""),
            "최근진전일": agenda.get("최근진전일", ""),
            "진전내용": agenda.get("진전내용", ""),
            "중요도": agenda.get("중요도", ""),
            "키워드": agenda.get("키워드", ""),
            "메모": agenda.get("메모", ""),
            "확인필요": agenda.get("확인필요", ""),
            "위도": agenda.get("위도", ""),
            "경도": agenda.get("경도", ""),
            "선정사유": agenda.get("_why", ""),
            "최근뉴스": [{"date": d, "title": t} for d, t in agenda.get("_news", [])[:8]],
            "관련고시": load_notices(agenda),
            "관련계획": load_plans(agenda),
            # 재료 수를 기획·초안 단계로 넘긴다. 적으면 글의 크기도
            # 거기에 맞춰야 한다 — 제목이 재료보다 커지지 않게.
            "재료수": agenda.get("_material", 0),
        }
        if DRY_RUN:
            print("시험 실행 — 안건 순서와 발행 기록을 건드리지 않습니다.")
            print("  현재 포인터: {} / 이번 선정: {}".format(
                read_last_agenda_id() or "(비어 있음)", agenda["id"]))
        else:
            write_last_agenda_id(agenda["id"])
            mark_published(agenda["id"])

    with open("collection_result.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    # ── 텔레그램 요약 ──
    lines = ["[이번 주 소재 수집 결과]", "카테고리: " + category_display, ""]

    if agenda is not None:
        a = result["agenda"]
        lines += [
            "현안: {} {}".format(a["id"], a["현안명"]),
            "단계: {} · 최근진전 {}".format(a["단계"] or "-", a["최근진전일"] or "-"),
            "선정사유: " + a["선정사유"],
        ]
        if a["확인필요"]:
            lines.append("확인필요: " + a["확인필요"])
        if a["관련고시"]:
            lines.append("")
            lines.append("관련 고시 {}건".format(len(a["관련고시"])))
            for n in a["관련고시"][-4:]:
                lines.append("  " + n["date"] + " " + n["title"][:50])
        if a.get("관련계획"):
            lines.append("")
            lines.append("재정계획 {}건".format(len(a["관련계획"])))
            for p in a["관련계획"][:3]:
                lines.append("  {} · 총 {}".format(
                    p["사업명"][:34], fmt_eok(p["총사업비"])))
        if a["최근뉴스"]:
            lines.append("")
            lines.append("최근 뉴스")
            for n in a["최근뉴스"][:5]:
                lines.append("  " + n["date"] + " " + n["title"][:50])
        odd = odd_materials(agenda,
                            [n["title"] for n in a["관련고시"]]
                            + [p["사업명"] for p in a.get("관련계획", [])])
        if odd:
            lines.append("")
            lines.append("⚠ 현안명과 안 맞는 재료 {}건 — 키워드를 확인하세요"
                         .format(len(odd)))
            for t in odd[:4]:
                lines.append("  ? " + str(t)[:50])

        if skip_log:
            lines.append("")
            lines.append("순환 판정")
            lines += ["  " + s for s in skip_log]
        lines.append("")

    # 밀린 까닭을 줄 끝에 그대로 적는다.
    #
    # 예전에는 1위가 '- ' 로만 찍혔고 그 기호가 범례에 없었다.
    # 왜 1위가 빠졌는지 알림만 보고는 알 수 없어, 코드를 열어 봐야
    # 알았다 (2026-10-26 · 11-02 두 번).
    for i, r in enumerate(rows):
        why = blocked.get(r["keyword"], "")
        if r["keyword"] == top_keyword:
            marker = "★ "
        elif why:
            marker = "· "          # 밀림 (까닭은 줄 끝에)
        elif i >= KEYWORD_POOL:
            marker = "  "          # 점수가 낮아 후보 밖
        else:
            marker = "- "          # 후보였으나 1위가 아님
        lines.append(
            marker + r["keyword"]
            + " | 블로그 " + str(r["blog"])
            + " | 카페 " + str(r["cafe"])
            + " | 기회 " + str(r.get("기회", "-")) + "배"
            + " | 트렌드 " + str(r["trend"])
            + " | 스코어 " + str(r["score"])
            + (" | 밀림: " + why if why else "")
        )
    lines += ["",
              "기회 = 카페 ÷ 블로그 (질문이 답보다 몇 배 많은가)",
              "★ 선정   · 밀림(까닭은 줄 끝)   "
              "- 후보였으나 1위 아님   (공백) 점수가 낮아 후보 밖"]
    if trend_note:
        lines.append(trend_note)
    if pick_note:
        lines.append(pick_note)
    lines += ["", "이번 주 대표 키워드: " + top_keyword]

    with open("telegram_message.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print("\n".join(lines))


if __name__ == "__main__":
    main()
