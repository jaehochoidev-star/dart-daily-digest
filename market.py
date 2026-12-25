"""Optional market caps using FSC's authorized public stock-price API.

Use one completed observation date strictly before the disclosure date (as of
that evening, today's prices are not published). Never blend dates/markets or
treat a failed page as empty success.
"""
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import unquote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

SOURCE = '금융위원회 주식시세정보 (공공데이터포털)'
URL = 'https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V3/getStockPriceInfo_V3'
PAGE_SIZE = 1000
MAX_PAGES = 20
MAX_LOOKBACK = 10


class MarketError(RuntimeError):
    pass


def unavailable(day, warning):
    return {'date': day, 'source': SOURCE, 'caps': {}, 'caps_as_of': None,
            'caps_status': 'unavailable', 'warnings': [warning]}


def get_page(session, key, day, market, page):
    try:
        response = session.get(URL, params={
            'serviceKey': unquote(key), 'resultType': 'json',
            'basDt': day.strftime('%Y%m%d'), 'mrktCls': market,
            'numOfRows': PAGE_SIZE, 'pageNo': page,
        }, timeout=(5, 10))
        response.raise_for_status()
        data = response.json()['response']
        if str(data['header']['resultCode']) != '00':
            raise MarketError('공공데이터 API 응답 오류. 활용신청·인증키·호출한도를 확인하세요.')
        body = data['body']
        total = int(body['totalCount'])
        size = int(body['numOfRows'])
        number = int(body['pageNo'])
        items = body.get('items') or {}
        rows = items.get('item', []) if isinstance(items, dict) else []
        if isinstance(rows, dict):
            rows = [rows]
        if total < 0 or size < 1 or number != page or not isinstance(rows, list):
            raise MarketError('공공데이터 페이지 정보 오류.')
        if len(rows) != min(size, max(0, total - (page-1)*size)):
            raise MarketError('공공데이터 페이지 누락.')
        return total, size, rows
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        # Do not expose response bodies or request URLs: they can contain the key.
        raise MarketError('공공데이터 API 통신 또는 응답 형식 오류.') from None


def fetch_market(session, key, day, market):
    caps = {}
    expected = None
    page_size = None
    for page in range(1, MAX_PAGES + 1):
        total, size, rows = get_page(session, key, day, market, page)
        if expected is None:
            expected, page_size = total, size
        if total != expected or size != page_size:
            raise MarketError('시가총액 페이지 수 또는 전체 종목 수 변경.')
        for row in rows:
            try:
                if row['basDt'] != day.strftime('%Y%m%d') or row['mrktCls'] != market:
                    raise MarketError('시가총액 기준일 또는 시장 불일치.')
                code = str(row['srtnCd']).strip()
                value = str(row['mrktTotAmt']).strip()
                if not re.fullmatch(r'[0-9A-Z]{6}', code) or not re.fullmatch(r'[0-9]+', value):
                    raise MarketError('시가총액 종목코드 또는 값 오류.')
                if code in caps:
                    raise MarketError('시가총액 중복 종목.')
                caps[code] = int(value)
            except (KeyError, TypeError, AttributeError):
                raise MarketError('시가총액 필수 항목 누락.') from None
        if len(caps) == expected:
            return caps
    raise MarketError('시가총액 페이지 제한 초과.')


def collect(day, session=None):
    report_day = date.fromisoformat(day)
    key = os.environ.get('FSC_PUBLIC_DATA_KEY', '').strip()
    if not key:
        return unavailable(day, '공공데이터 인증키 미설정: FSC_PUBLIC_DATA_KEY 등록이 필요합니다.')
    session = session or requests.Session()
    session.mount('https://', HTTPAdapter(max_retries=Retry(
        total=1, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])))
    try:
        for offset in range(1, MAX_LOOKBACK + 1):
            candidate = report_day - timedelta(days=offset)
            if candidate.weekday() >= 5:
                continue
            a = fetch_market(session, key, candidate, 'KOSPI')
            b = fetch_market(session, key, candidate, 'KOSDAQ')
            if not a and not b:
                # Weekend/holiday or not yet published. Try an earlier session.
                continue
            if not a or not b or set(a).intersection(b):
                raise MarketError('코스피·코스닥 시가총액 자료가 불완전합니다.')
            caps = {k: v for k, v in {**a, **b}.items() if v > 0}
            if not any(v > 0 for v in a.values()) or not any(v > 0 for v in b.values()):
                raise MarketError('유효한 시가총액이 없는 시장이 있습니다.')
            return {'date': day, 'source': SOURCE, 'caps': caps,
                    'caps_as_of': candidate.isoformat(), 'caps_status': 'ok', 'warnings': []}
    except MarketError as error:
        return unavailable(day, str(error))
    return unavailable(day, '최근 10일 내 공공데이터 시가총액을 확인하지 못했습니다.')


if __name__ == '__main__':
    Path(sys.argv[2]).write_text(json.dumps(collect(sys.argv[1]), ensure_ascii=False, allow_nan=False), encoding='utf-8')
