import unittest
from unittest.mock import patch

from examples.safeguards.check import commit, repeated, verify


class Safeguards(unittest.TestCase):
    def test_consecutive_only(self):
        self.assertTrue(repeated(['1 2', '2 3']))
        self.assertFalse(repeated(['1', '', '1', '2']))

    def test_empty_squash_is_not_a_preflight(self):
        with patch('examples.safeguards.check.commit', wraps=commit) as lookup:
            lookup.side_effect = [('tree', ['base', 'head']), ValueError('empty')]
            with self.assertRaises(ValueError):
                verify('merge', 'base', 'head', 'base', 'head', landed='')

    def test_require_full_commit(self):
        for value in ('HEAD', 'abcd123', '--all'):
            with self.assertRaises(ValueError):
                commit(value)

    @patch('examples.safeguards.check.commit')
    def test_squash(self, lookup):
        inputs = ('tested', 'base', 'approved', 'base', 'approved')
        merge = ('tree', ['base', 'approved'])
        lookup.side_effect = [merge, ('tree', ['base'])]
        self.assertEqual(verify(*inputs, landed='landed'), 'tree')
        for result in [('wrong', ['base']), ('tree', ['other'])]:
            lookup.side_effect = [merge, result]
            with self.assertRaises(ValueError):
                verify(*inputs, landed='landed')
        lookup.side_effect = [('tree', ['wrong', 'approved'])]
        with self.assertRaises(ValueError):
            verify(*inputs)
        with self.assertRaises(ValueError):
            verify(*inputs[:-1], 'changed')
