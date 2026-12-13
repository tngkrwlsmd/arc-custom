import unittest
from build import next_version_code

class VersionCodeTest(unittest.TestCase):
    def test_existing_local_upgrade(self):
        self.assertEqual(next_version_code(20012670,20012674),20012681)
    def test_previous_release_monotonic(self):
        self.assertEqual(next_version_code(20012670,20012681),20012682)
    def test_upstream_monotonic(self):
        self.assertEqual(next_version_code(20012700,20012681),20012702)
    def test_overflow(self):
        with self.assertRaises(ValueError):
            next_version_code(2100000000,20012681)

if __name__=="__main__":
    unittest.main()
