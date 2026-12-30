import unittest
from institution_curriculum import planned_only
from career_dna import training_range
class CurriculumGuardTest(unittest.TestCase):
 def test_planned_skills_do_not_establish_completed_curriculum(self):
  sources=[{"quote":"The school needs to introduce specialist skills so students can begin acrobatics training."}]
  self.assertTrue(planned_only("acrobatics", sources))
  meta={"context_confirmed":True,"training_depth":"complementary","sources":sources}
  school={"tiers":{"acrobatics":"C"},"style_metadata":{"acrobatics":meta}}
  self.assertIsNone(training_range({"kind":"vocational","training_stage":"graduated"},"acrobatics",school))
  meta["locked"]=True
  self.assertEqual(training_range({"kind":"vocational","training_stage":"graduated"},"acrobatics",school),(25,40))
 def test_abbreviated_acro_and_wrapped_lines_preserve_future_context(self):
  self.assertTrue(planned_only("acrobatics",[{"quote":"Leaders need to expand provision so students can\n begin specialist skills, including acro and aerial hoop."}]))
 def test_actual_syllabus_and_independent_actual_provision_survive(self):
  actual={"quote":"Students will study acrobatics as part of the full-time course."}
  self.assertFalse(planned_only("acrobatics",[actual]))
  self.assertFalse(planned_only("acrobatics",[{"quote":"We plan to introduce acrobatics."},actual]))
  self.assertFalse(planned_only("jazz",[{"quote":"We plan to introduce acrobatics. The course includes jazz."}]))
if __name__ == "__main__": unittest.main()
