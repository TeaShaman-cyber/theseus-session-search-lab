import unittest
from sql_report import procedural_complexity


class SQLCalibration(unittest.TestCase):
    def test_if_two_paths(self):
        source = """CREATE FUNCTION f(x boolean) RETURNS int LANGUAGE plpgsql AS $$
        BEGIN IF x THEN RETURN 1; ELSE RETURN 0; END IF; END $$;"""
        self.assertEqual(procedural_complexity(source), 2)

    def test_loop_and_if(self):
        source = """CREATE FUNCTION f(x int) RETURNS int LANGUAGE plpgsql AS $$
        BEGIN WHILE x > 0 LOOP IF x = 1 THEN RETURN x; END IF; x := x-1; END LOOP; RETURN 0; END $$;"""
        self.assertEqual(procedural_complexity(source), 3)
