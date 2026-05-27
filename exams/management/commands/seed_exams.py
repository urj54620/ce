from django.core.management.base import BaseCommand
from exams.models import Exam, ExamStage, Paper, ExamPaper


class Command(BaseCommand):
    help = "Seed ExamPaper mappings"

    def handle(self, *args, **kwargs):

        def link_paper(exam_name, stage_name, paper_name, order):
            exam = Exam.objects.get(name=exam_name)
            stage = ExamStage.objects.get(exam=exam, name=stage_name)
            paper = Paper.objects.get(name=paper_name)

            obj, created = ExamPaper.objects.get_or_create(
                exam=exam,
                stage=stage,
                paper=paper,
                defaults={
                    "order": order,
                    "is_active": True,
                }
            )

            if not created:
                obj.order = order
                obj.is_active = True
                obj.save()

            self.stdout.write(
                f"{'CREATED' if created else 'UPDATED'} → {exam.name} | {stage.name} | {paper.name}"
            )

        # DSSSB JE
        for exam_name, stream_paper in [
            ("DSSSB JE Civil", "DSSSB JE Civil Engineering Section"),
            ("DSSSB JE Electrical", "DSSSB JE Electrical Engineering Section"),
            ("DSSSB JE Mechanical", "DSSSB JE Mechanical Engineering Section"),
        ]:
            link_paper(exam_name, "Tier I", "DSSSB JE Paper I General Section", 1)
            link_paper(exam_name, "Tier I", stream_paper, 2)

        # SSC JE
        for exam_name, stream_paper in [
            ("SSC JE Civil", "SSC JE Civil Engineering Paper II"),
            ("SSC JE Electrical", "SSC JE Electrical Engineering Paper II"),
            ("SSC JE Mechanical", "SSC JE Mechanical Engineering Paper II"),
        ]:
            link_paper(exam_name, "Paper I", "SSC JE Paper I General Engineering and General Awareness", 1)
            link_paper(exam_name, "Paper II", stream_paper, 1)

        # NET
        for exam_name, subject_paper in [
            ("UGC NET-JRF Political Science", "UGC NET Political Science Paper II"),
            ("UGC NET-JRF Education", "UGC NET Education Paper II"),
            ("UGC NET-JRF Sociology", "UGC NET Sociology Paper II"),
            ("UGC NET-JRF History", "UGC NET History Paper II"),
        ]:
            link_paper(exam_name, "NET Examination", "UGC NET Paper I Teaching and Research Aptitude", 1)
            link_paper(exam_name, "NET Examination", subject_paper, 2)

        self.stdout.write(self.style.SUCCESS("✅ ExamPaper seeding complete"))