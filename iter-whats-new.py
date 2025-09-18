# -*- coding: utf-8 -*-
import os
import json
import sys
import time
from datetime import datetime

try:
    import requests
    from bs4 import BeautifulSoup
    from dotenv import load_dotenv
except ImportError:
    print("[오류] 필요한 라이브러리가 없습니다. 다음 명령을 실행하세요:")
    print("pip install requests beautifulsoup4 python-dotenv")
    sys.exit(1)

# .env 파일 자동 로딩
load_dotenv()

from urllib.parse import urljoin

URL = "https://www.iter.org/search"
SAVE_FILE = "last_news.json"

# --- 추가된 상수/함수 ---
OPENAI_API_BASE = os.getenv("OPENAI_API_BASE", "https://api.openai.com/v1")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")


def translate_text(text, target_lang="ko"):
    """영문 텍스트를 한국어로 번역 (경량 번역 모델 사용).
    429 오류 발생 시 대기 후 재시도."""
    if not text:
        return None
    if not OPENAI_API_KEY:
        print("[경고] OPENAI_API_KEY가 설정되지 않아 번역을 건너뜁니다.")
        return None

    # 본문을 3000자로 제한, 초과 시 "... 더보기" 추가
    if len(text) > 3000:
        text = text[:3000] + "\n... 더보기"

    try:
        headers = {
            "Authorization": f"Bearer {OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": "gpt-4o-mini",
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "당신은 전문 기술 번역가입니다. "
                        "한국어로 번역하되 기술 용어와 숫자는 보존하십시오. "
                        "요약이나 설명은 덧붙이지 말고 번역문만 출력하십시오."
                    ),
                },
                {
                    "role": "user",
                    "content": f"다음을 한국어로 번역하세요:\n\n{text}",
                },
            ],
            "temperature": 0.2,
        }

        for attempt in range(3):  # 최대 3회 재시도
            resp = requests.post(
                f"{OPENAI_API_BASE}/chat/completions",
                json=payload,
                headers=headers,
                timeout=60,
                verify=False
            )

            if resp.status_code == 429:
                wait_time = 5 * (attempt + 1)
                print(f"[안내] 요청이 많아 {wait_time}초 대기 후 재시도합니다...")
                time.sleep(wait_time)
                continue

            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()

        print("[경고] 재시도 후에도 번역 실패.")
        return None

    except Exception as e:
        print(f"[경고] 번역 실패: {e}")
        return None


def fetch_article_body(url):
    """ITER 뉴스/아이템 페이지에서 본문 텍스트를 가져와 추출 (구독 안내문 무시)."""
    try:
        r = requests.get(url, timeout=30, verify=False)
        r.raise_for_status()
        s = BeautifulSoup(r.text, "html.parser")

        # 본문 컨테이너 후보 확장
        container = (
            s.find("div", class_="content-rte")
            or s.find("div", class_="paragraph-text")
            or s.find("div", class_="paragraph-text__container")
            or s.find("div", class_="paragraph-text__items")
            or s.find("div", class_="node__content")
            or s.find("div", class_="page__content")
            or s.find("div", class_="content")
            or s.find("div", class_="field__item")
            or s.find("article")
        )
        search_scope = container if container else s

        # 제외할 안내문 패턴 정의
        ignore_phrases = [
            "Your email address will only be used",
            "ITER Newsline",
            "ITER Magazine - French only",
            "ITER Open Doors Day - Notifications",
        ]

        parts = []
        for tag in search_scope.find_all(["p", "li"]):
            text = tag.get_text(" ", strip=True)
            if not text:
                continue
            if any(phrase in text for phrase in ignore_phrases):
                continue
            parts.append(text)

        return "\n".join(parts).strip()[:8000]
    except Exception as e:
        print(f"[경고] 기사 본문을 가져오거나 파싱하지 못했습니다: {e}")
        return ""


def load_previous_results():
    """이전에 저장된 뉴스 항목 링크를 파일에서 불러옴."""
    if not os.path.exists(SAVE_FILE):
        return []
    try:
        with open(SAVE_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
            return []
    except (json.JSONDecodeError, FileNotFoundError):
        return []


def save_current_results(items):
    """현재 뉴스 항목 리스트를 파일에 저장."""
    with open(SAVE_FILE, 'w', encoding='utf-8') as f:
        json.dump(items, f, indent=4, ensure_ascii=False)


def parse_date(date_str):
    """날짜 문자열 'DD Mon YYYY'를 'YYYY/MM/DD' 형식으로 변환."""
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str.strip(), '%d %b %Y').strftime('%Y/%m/%d')
    except ValueError:
        return None


def main():
    """최신 뉴스 페이지만 확인하여 새로운 뉴스가 있는지 비교."""
    requests.packages.urllib3.disable_warnings(requests.packages.urllib3.exceptions.InsecureRequestWarning)

    previous_items = load_previous_results()
    previous_links = set(item['link'] for item in previous_items)
    new_items = []

    try:
        print("최신 뉴스 페이지(1페이지) 확인 중...")
        response = requests.get(URL, timeout=30, verify=False)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, 'html.parser')

        results = soup.find_all(['a', 'div'], class_='thumbnail-event-wide')
        for result in results:
            title_tag = result.find('h4', class_='thumbnail-event-wide__title')
            type_tag = result.find('span', class_='thumbnail-event-wide__content-type')
            date_tag = result.find('div', class_='thumbnail-event-wide__date')

            if not all([title_tag, type_tag, date_tag]):
                continue

            title = title_tag.get_text(strip=True)
            item_type = type_tag.get_text(strip=True)
            date_str = date_tag.get_text(strip=True)
            formatted_date = parse_date(date_str)

            link = result.get('href') if result.name == 'a' else None
            if not link:
                continue

            link = urljoin(URL, link)

            if link not in previous_links:
                item = {
                    "date": formatted_date,
                    "title": title,
                    "type": item_type,
                    "link": link
                }
                new_items.append(item)

    except requests.exceptions.RequestException as e:
        print(f"[오류] URL을 가져오지 못했습니다: {e}")
        return

    if new_items:
        print(f"💾 문의: KO DA 사업예산팀 유성영 (syryu@kfe.re.kr)")
        print(f"✨ 새로운 뉴스 {len(new_items)}건 발견:")
        for item in new_items:
            print(f"- [{item['date']}] {item['title']} ({item['type']})")
            print(f"  링크: {item['link']}")

            body_en = fetch_article_body(item['link'])
            if body_en:
                ko = translate_text(body_en, target_lang="ko")
                if ko:
                    print("  --- 한국어 번역 ---")
                    for line in ko.splitlines():
                        print(f"  {line}")
                else:
                    print("  [안내] 번역을 생략했습니다 (키 미설정 또는 오류).")
            else:
                print("  [안내] 원문 본문을 가져오지 못했습니다.")

        combined = previous_items + new_items
        save_current_results(combined)
        print(f"총 {len(combined)}건을 {SAVE_FILE}에 저장했습니다.")
    else:
        print("✅ 새로운 뉴스가 없습니다.")


if __name__ == "__main__":
    main()