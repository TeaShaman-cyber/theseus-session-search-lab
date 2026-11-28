"""Shared synthetic CLI validation contract; no hosted tool invocation."""
import argparse
import itertools
import unittest

from scripts import arcade_activate_generation as activation
from scripts import arcade_mark_bundle_ready as ready
from scripts import arcade_materialize_bundle as materialize


BASE = dict(neon_project_id="p-1", neon_branch_id="br-x", neon_database_name="db_1",
            generation_id="a" * 64, expected_previous_generation_id="b" * 64,
            expected_source_manifest_sha256="c" * 64, expected_bundle_sha256="d" * 64,
            drive_file_id="valid_id_123")
PROJECT = ("neon_project_id", ["p", "a" * 60],
           ["", "a" * 61, "UPPER", "a/b", "p\n"], "NEON_PROJECT_ID_INVALID")
BRANCH = ("neon_branch_id", ["br-x", "br-" + "a" * 60],
          ["br-", "x", "br-" + "a" * 61, "br-x\n"], "NEON_BRANCH_ID_INVALID")
DATABASE = ("neon_database_name", ["a", "A_1.b-2", "a" * 63],
            ["", "-a", "a" * 64, "a/b", "a\n"], "NEON_DATABASE_NAME_INVALID")


def hex_rule(field, code, *, null_allowed=False):
    valid = ["a" * 64, "0" * 64]
    invalid = ["", "a" * 63, "a" * 65, "A" * 64, "g" * 64, "a" * 64 + "\n"]
    if null_allowed:
        valid.append("NULL")
        invalid.append("null")
    else:
        invalid.append("NULL")
    return field, valid, invalid, code


GENERATION = hex_rule("generation_id", "GENERATION_ID_INVALID")
CONTRACTS = [
    (activation, activation.ActivationOpsError, [
        PROJECT, BRANCH, GENERATION,
        hex_rule("expected_previous_generation_id", "EXPECTED_PREVIOUS_GENERATION_ID_INVALID", null_allowed=True),
        DATABASE,
    ]),
    (ready, ready.ReadyOpsError, [
        PROJECT, BRANCH, GENERATION,
        hex_rule("expected_source_manifest_sha256", "SOURCE_MANIFEST_SHA256_INVALID"), DATABASE,
    ]),
    (materialize, materialize.MaterializeOpsError, [
        ("drive_file_id", ["a" * 10, "a" * 200], ["a" * 9, "a" * 201, "a/bbbbbbbbb", "a" * 10 + "\n"],
         "DRIVE_FILE_ID_INVALID"),
        hex_rule("expected_bundle_sha256", "EXPECTED_BUNDLE_SHA256_INVALID"),
        PROJECT, BRANCH, DATABASE,
    ]),
]


class ArcadeValidationMatrix(unittest.TestCase):
    def assert_invalid(self, module, error_type, changes, code):
        with self.assertRaises(error_type) as error:
            module._validate(argparse.Namespace(**(BASE | changes)))
        self.assertEqual(str(error.exception), code)

    def test_valid_and_invalid_equivalence_classes(self):
        for module, error_type, rules in CONTRACTS:
            with self.subTest(operation=module.__name__, case="baseline"):
                self.assertIsNone(module._validate(argparse.Namespace(**BASE)))
            for field, valid, invalid, code in rules:
                for value in valid:
                    with self.subTest(operation=module.__name__, field=field, valid=value):
                        self.assertIsNone(module._validate(argparse.Namespace(**(BASE | {field: value}))))
                for value in invalid:
                    with self.subTest(operation=module.__name__, field=field, invalid=value):
                        self.assert_invalid(module, error_type, {field: value}, code)

    def test_all_pairs_of_invalid_fields_preserve_error_precedence(self):
        for module, error_type, rules in CONTRACTS:
            for first, second in itertools.combinations(rules, 2):
                with self.subTest(operation=module.__name__, first=first[0], second=second[0]):
                    self.assert_invalid(module, error_type,
                                        {first[0]: first[2][0], second[0]: second[2][0]}, first[3])
