"""Synthetic self-tests for the scorer; not benchmark ground truth."""
import unittest

from score import disagreements, score


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{
            'repo': 'example/repo', 'file': 'app.py',
            'sites': [
                {'line': 1, 'column': 1, 'library': 'requests', 'method': 'GET',
                 'path': '/items', 'url_kind': 'literal', 'base': 'literal'},
                {'line': 2, 'column': 1, 'library': 'requests', 'method': 'POST',
                 'path': None, 'url_kind': 'dynamic', 'base': 'unresolved'},
            ],
            'lookalikes': [{'line': 3, 'column': 1}], 'out_of_scope': [{'line': 4, 'column': 1}],
            'ambiguous': [],
        }]

    def test_site_metrics(self):
        block = {
            'calls': [
                {'file': 'app.py', 'line': 1, 'column': 1, 'method': 'GET', 'path': '/items'},
                {'file': 'app.py', 'line': 3, 'column': 1, 'method': 'GET', 'path': '/key'},
                {'file': 'app.py', 'line': 4, 'column': 1, 'method': 'GET', 'path': '/other'},
            ],
            'coverage': {'unresolved_calls': [
                {'file': 'app.py', 'line': 2, 'column': 1, 'method': 'POST'},
            ]},
        }
        actual = score(self.rows, {'example/repo': block})
        self.assertAlmostEqual(actual['precision'], 2/3)
        self.assertEqual(actual['recall'], 1)
        self.assertEqual(actual['method_accuracy'], 1)
        self.assertEqual(actual['url_accuracy'], 1)
        self.assertEqual(actual['dynamic_label_accuracy'], 1)
        self.assertEqual(actual['lookalike_fpr'], 1)

    def test_agreement_counts_negative_categories(self):
        second = [{**self.rows[0], 'lookalikes': [], 'ambiguous': [{'line': 3, 'column': 1}]}]
        result = disagreements(self.rows, second)
        self.assertEqual(result['disagreements'], 1)
        self.assertEqual(result['sites_in_union'], 4)
        self.assertEqual(result['rate'], .25)


if __name__ == '__main__':
    unittest.main()


def test_unresolved_client_base_scores_as_dynamic():
    rows = [{'repo': 'r', 'file': 'f.py', 'sites': [], 'lookalikes': [], 'out_of_scope': [], 'ambiguous': []}]
    call = {'file': 'f.py', 'line': 1, 'column': 0, 'method': 'GET', 'path': '/items',
            'note': 'HTTP client base URL not statically resolved'}
    result = score(rows, {'r': {'calls': [call], 'coverage': {'unresolved_calls': []}}})
    assert result['dynamic_predictions'] == 1
