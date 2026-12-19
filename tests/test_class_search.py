import unittest

from noaa21_downloader.class_search import parse_footprint, parse_result_rows, point_in_polygon


class ClassSearchTests(unittest.TestCase):
    def test_result_and_footprint_parsing(self):
        result = '''<tr><td><a href="/details/VIIRS_RDR/1/abc">3</a></td><td>
        <input name="items[2].uuid" value="abc" /></td><td>1645370428</td><td>J02</td>
        <td>VIIRS Science RDR</td><td>2025-05-02 19:40:13.050</td><td>2025-05-02 19:45:54.450</td>
        <td>RNSCA-RVIR<wbr>S_j02_test.h5</td><td>12833</td></tr>'''
        rows = parse_result_rows(result)
        self.assertEqual(rows[0]["filename"], "RNSCA-RVIRS_j02_test.h5")
        detail = ''.join(f'<input name="{c}_{a}" type="hidden" value="{v}" />'
                         for c, a, v in (("nw","latitude",32.91),("nw","longitude",-115.13),
                         ("ne","latitude",37.54),("ne","longitude",-84.75),
                         ("se","latitude",32.61),("se","longitude",-84.2),
                         ("sw","latitude",28.23),("sw","longitude",-112.98)))
        footprint = parse_footprint(detail)
        self.assertTrue(point_in_polygon(35.44, -88.63, footprint))
        self.assertFalse(point_in_polygon(40.0, -88.63, footprint))


if __name__ == "__main__":
    unittest.main()
