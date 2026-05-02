from django.core.management.base import BaseCommand
from django.db import transaction

from exams.models import (
    Exam,
    ExamStage,
    Paper,
    ExamPaper,
    PaperChoiceGroup,
    PaperChoice,
)


class Command(BaseCommand):
    help = "Seed UPSC CSE Mains optional papers"

    def get_or_create_paper(self, name, code=None, paper_type="conventional"):
        paper, created = Paper.objects.get_or_create(
            name=name,
            defaults={
                "code": code,
                "paper_type": paper_type,
                "is_active": True,
            },
        )

        changed = False

        if code and not paper.code:
            paper.code = code
            changed = True

        if paper.paper_type != paper_type:
            paper.paper_type = paper_type
            changed = True

        if changed:
            paper.save()

        return paper, created

    def get_or_create_choice_group(self, exam, stage):
        group, created = PaperChoiceGroup.objects.get_or_create(
            exam=exam,
            stage=stage,
            name="Optional Subject",
            defaults={
                "selection_type": "exactly_one",
                "min_choices": 1,
                "max_choices": 1,
                "is_active": True,
                "note": "Candidate selects exactly one optional subject.",
            },
        )

        return group, created

    def get_or_create_choice(self, choice_group, name, code=None, order=1):
        choice, created = PaperChoice.objects.get_or_create(
            choice_group=choice_group,
            name=name,
            defaults={
                "code": code,
                "order": order,
                "is_active": True,
            },
        )

        changed = False

        if code and not choice.code:
            choice.code = code
            changed = True

        if choice.order != order:
            choice.order = order
            changed = True

        if changed:
            choice.save()

        return choice, created

    def link_optional_paper(self, exam, stage, paper, choice_group, choice, order):
        exam_paper, created = ExamPaper.objects.get_or_create(
            exam=exam,
            stage=stage,
            paper=paper,
            defaults={
                "order": order,
                "paper_role": "optional",
                "choice_group": choice_group,
                "choice": choice,
                "is_qualifying": False,
                "marks_counted": True,
                "is_active": True,
            },
        )

        exam_paper.order = order
        exam_paper.paper_role = "optional"
        exam_paper.choice_group = choice_group
        exam_paper.choice = choice
        exam_paper.is_qualifying = False
        exam_paper.marks_counted = True
        exam_paper.is_active = True
        exam_paper.save()

        return exam_paper, created

    @transaction.atomic
    def handle(self, *args, **options):
        exam = Exam.objects.get(name="UPSC Civil Services Examination")
        stage = ExamStage.objects.get(exam=exam, name="Main Examination")

        choice_group, group_created = self.get_or_create_choice_group(exam, stage)

        self.stdout.write(
            f"{'CREATED' if group_created else 'EXISTS'} → Choice Group: {choice_group.name}"
        )

        optional_subjects = [
            {
                "name": "Political Science and International Relations",
                "code": "PSIR",
                "order": 1,
                "papers": [
                    ("UPSC CSE Optional Political Science Paper I", "CSE-M-OPT-PSIR-P1"),
                    ("UPSC CSE Optional Political Science Paper II", "CSE-M-OPT-PSIR-P2"),
                ],
            },
            {
                "name": "Sociology",
                "code": "SOC",
                "order": 2,
                "papers": [
                    ("UPSC CSE Optional Sociology Paper I", "CSE-M-OPT-SOC-P1"),
                    ("UPSC CSE Optional Sociology Paper II", "CSE-M-OPT-SOC-P2"),
                ],
            },
            {
                "name": "Anthropology",
                "code": "ANTH",
                "order": 3,
                "papers": [
                    ("UPSC CSE Optional Anthropology Paper I", "CSE-M-OPT-ANTH-P1"),
                    ("UPSC CSE Optional Anthropology Paper II", "CSE-M-OPT-ANTH-P2"),
                ],
            },
            {
                "name": "History",
                "code": "HIST",
                "order": 4,
                "papers": [
                    ("UPSC CSE Optional History Paper I", "CSE-M-OPT-HIST-P1"),
                    ("UPSC CSE Optional History Paper II", "CSE-M-OPT-HIST-P2"),
                ],
            },
            {
                "name": "Geography",
                "code": "GEO",
                "order": 5,
                "papers": [
                    ("UPSC CSE Optional Geography Paper I", "CSE-M-OPT-GEO-P1"),
                    ("UPSC CSE Optional Geography Paper II", "CSE-M-OPT-GEO-P2"),
                ],
            },
            {
                "name": "Public Administration",
                "code": "PUBAD",
                "order": 6,
                "papers": [
                    ("UPSC CSE Optional Public Administration Paper I", "CSE-M-OPT-PUBAD-P1"),
                    ("UPSC CSE Optional Public Administration Paper II", "CSE-M-OPT-PUBAD-P2"),
                ],
            },
        ]

        order_counter = 20

        for subject in optional_subjects:
            choice, choice_created = self.get_or_create_choice(
                choice_group=choice_group,
                name=subject["name"],
                code=subject["code"],
                order=subject["order"],
            )

            self.stdout.write(
                f"{'CREATED' if choice_created else 'EXISTS'} → Choice: {choice.name}"
            )

            for paper_name, paper_code in subject["papers"]:
                paper, paper_created = self.get_or_create_paper(
                    name=paper_name,
                    code=paper_code,
                    paper_type="conventional",
                )

                exam_paper, ep_created = self.link_optional_paper(
                    exam=exam,
                    stage=stage,
                    paper=paper,
                    choice_group=choice_group,
                    choice=choice,
                    order=order_counter,
                )

                self.stdout.write(
                    f"{'CREATED' if ep_created else 'UPDATED'} → "
                    f"{exam.name} | {stage.name} | {choice.name} | {paper.name}"
                )

                order_counter += 1

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("✅ UPSC CSE optional papers seeded successfully."))
        self.stdout.write(f"PaperChoiceGroup count: {PaperChoiceGroup.objects.count()}")
        self.stdout.write(f"PaperChoice count: {PaperChoice.objects.count()}")
        self.stdout.write(f"ExamPaper count: {ExamPaper.objects.count()}")