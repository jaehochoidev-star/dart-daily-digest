import unittest
from unittest.mock import Mock, patch

import requests

from market import collect, URL


def row(day, market, code, cap):
    return {'basDt': day, 'mrktCls': market, 'srtnCd': code, 'mrktTotAmt': str(cap)}


def page(rows, total=None, size=1000, number=1, code='00'):
    response = Mock()
    response.json.return_value = {'response': {
        'header': {'resultCode': code}, 'body': {
            'totalCount': len(rows) if total is None else total, 'numOfRows': size,
            'pageNo': number, 'items': {'item': rows}}}}
    return response


class MarketTests(unittest.TestCase):
    @patch.dict('os.environ', {'FSC_PUBLIC_DATA_KEY': 'secret%2Bkey'})
    def test_monday_previous_friday_paginated(self):
        s = Mock()
        day = '20261002'
        s.get.side_effect = [
            page([row(day,'KOSPI','005930',100)], total=2, size=1),
            page([row(day,'KOSPI','000660',200)], total=2, size=1, number=2),
            page([row(day,'KOSDAQ','123456',300)])]
        result = collect('2026-10-05', s)
        self.assertEqual(result['caps_as_of'], '2026-10-02')
        self.assertEqual(result['caps'], {'005930':100,'000660':200,'123456':300})
        self.assertEqual(result['caps_status'], 'ok')
        self.assertEqual(result['warnings'], [])
        # Keep the operation suffix aligned with the official V3 documentation.
        self.assertEqual(URL, 'https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V3/getStockPriceInfo_V3')
        for call in s.get.call_args_list:
            self.assertEqual(call.args[0], URL)
            self.assertEqual(call.kwargs['params']['basDt'], day)
            self.assertEqual(call.kwargs['params']['serviceKey'], 'secret+key')

    @patch.dict('os.environ', {'FSC_PUBLIC_DATA_KEY': 'secret'})
    def test_holiday_both_empty_uses_older_date(self):
        s = Mock()
        s.get.side_effect = [page([]),page([]),
                             page([row('20261224','KOSPI','005930',100)]),
                             page([row('20261224','KOSDAQ','123456',200)])]
        result = collect('2026-12-28', s)
        self.assertEqual(result['caps_as_of'], '2026-12-24')
        self.assertEqual([x.kwargs['params']['basDt'] for x in s.get.call_args_list],
                         ['20261225','20261225','20261224','20261224'])

    @patch.dict('os.environ', {'FSC_PUBLIC_DATA_KEY': 'secret'})
    def test_one_market_empty_does_not_mix_dates(self):
        s = Mock()
        s.get.side_effect = [page([row('20261005','KOSPI','005930',100)]),page([])]
        result = collect('2026-10-06', s)
        self.assertEqual(result['caps_status'], 'unavailable')
        self.assertEqual(result['caps'], {})
        self.assertIsNone(result['caps_as_of'])
        self.assertEqual(s.get.call_count, 2)

    @patch.dict('os.environ', {'FSC_PUBLIC_DATA_KEY': 'secret'})
    def test_missing_page_and_duplicate_rejected(self):
        d='20261005'
        for responses in [
            [page([row(d,'KOSPI','005930',1)], total=2, size=1),page([],total=2,size=1,number=2)],
            [page([row(d,'KOSPI','005930',1)], total=2, size=1),page([row(d,'KOSPI','005930',1)],total=2,size=1,number=2)],
        ]:
            s=Mock(); s.get.side_effect=responses
            self.assertEqual(collect('2026-10-06',s)['caps_status'],'unavailable')

    @patch.dict('os.environ', {'FSC_PUBLIC_DATA_KEY': 'secret'})
    def test_wrong_date_and_bad_value_rejected(self):
        for data in [row('20261004','KOSPI','005930',1),row('20261005','KOSDAQ','005930',1),
                     row('20261005','KOSPI','005930','bad')]:
            s=Mock();s.get.return_value=page([data])
            self.assertEqual(collect('2026-10-06',s)['caps_status'],'unavailable')

    @patch.dict('os.environ', {'FSC_PUBLIC_DATA_KEY': 'secret'})
    def test_http_error_not_empty_and_no_secret_in_error(self):
        s=Mock();s.get.side_effect=requests.RequestException('URL contains secret')
        result=collect('2026-10-06',s)
        self.assertEqual(result['caps_status'],'unavailable')
        self.assertNotIn('secret',str(result))
        self.assertEqual(s.get.call_count,1)

    @patch.dict('os.environ', {'FSC_PUBLIC_DATA_KEY': 'secret'})
    def test_api_error_not_empty(self):
        s=Mock();s.get.return_value=page([],code='30')
        self.assertEqual(collect('2026-10-06',s)['caps_status'],'unavailable')
        self.assertEqual(s.get.call_count,1)

    @patch.dict('os.environ', {'FSC_PUBLIC_DATA_KEY': 'secret'})
    def test_bounded_empty_result(self):
        s=Mock();s.get.return_value=page([])
        self.assertEqual(collect('2026-10-06',s)['caps_status'],'unavailable')
        self.assertLessEqual(s.get.call_count,20)
