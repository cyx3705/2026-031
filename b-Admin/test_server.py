import datetime as dt
import gzip
import json
import pathlib
import tempfile
import unittest
from server import summarize


class StatisticsTest(unittest.TestCase):
    def test_rotation_timezone_dedup_and_exclusions(self):
        today = dt.date(2026, 11, 12)
        def row(**overrides):
            return json.dumps(dict(dict(time='2026-11-11T18:00:00+00:00', path='/',
                method='GET', status=200, ip='1.2.3.4', agent='Mozilla Chrome/140.0', referer=''), **overrides))
        # gzip and active log share an IP, count it once across the requested period.
        with tempfile.TemporaryDirectory() as directory:
            p = pathlib.Path(directory)
            with gzip.open(p/'access.log.1.gz', 'wt') as f:
                f.write(row()+'\n')
            records = [row(), row(path='/assets/site.css'), row(path='/page.html', ip='5.6.7.8', referer='https://example.com/a'),
                row(path='/assets/site.css', ip='5.6.7.8'),
                row(path='/admin/api/stats'), row(path='/assets/file.glb'), row(status=404),
                row(method='POST'), row(agent='Googlebot'), row(time='2026-10-01T00:00:00Z'),
                '{invalid json', row(referer='http://[bad')]
            (p/'access.log').write_text('\n'.join(records))
            result = summarize(str(p/'access.log*'), 7, today)
        self.assertEqual(result['totals'], {'views': 3, 'ips': 2, 'bots': 1})
        self.assertEqual(result['daily'][-1]['views'], 3)
        self.assertEqual(result['sources'], [('直接访问', 2), ('example.com', 1)])
        self.assertNotIn('ip', result['recent'][0])

    def test_scanners_empty_ua_and_probe_ips_filtered_as_bots(self):
        today = dt.date(2026, 12, 9)
        def row(**overrides):
            return json.dumps(dict(dict(time='2026-12-09T02:00:00+08:00', path='/index.html',
                method='GET', status=200, ip='9.9.9.9', agent='Mozilla Chrome/140.0', referer=''), **overrides))
        with tempfile.TemporaryDirectory() as directory:
            p = pathlib.Path(directory)
            records = [
                row(ip='1.1.1.1'),
                row(ip='1.1.1.1', path='/assets/site.css'),
                row(ip='2.2.2.2', agent=''),
                row(ip='2.2.2.3', agent='Mozilla/5.0 (compatible; CensysInspect/1.1; +https://about.censys.io/)'),
                row(ip='2.2.2.4', agent='Hello from Palo Alto Networks, find out more about our scans in https://docs-cortex.paloaltonetworks.com/r/1/Cortex-Xpanse/Scanning-activity'),
                row(ip='2.2.2.5', agent='Mozilla/5.0 (Linux; Android 9; ASUS_X00TD; Flow) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/359.0.0.288 Mobile Safari/537.36'),
                row(ip='3.3.3.3'),
                row(ip='3.3.3.3', path='/assets/site.css'),
                row(ip='3.3.3.3', path='/.env', status=404),
                row(ip='4.4.4.4'),
                row(ip='4.4.4.4', path='/assets/site.js'),
                row(ip='59.82.135.10'),
                row(ip='59.82.135.10', path='/assets/site.css'),
            ]
            (p/'access.log').write_text('\n'.join(records))
            result = summarize(str(p/'access.log*'), 7, today)
        self.assertEqual(result['totals'], {'views': 1, 'ips': 1, 'bots': 7})


if __name__ == '__main__':
    unittest.main()
