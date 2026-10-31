import pytest

from worker.ai.analysis_grounding import ground_extraction, resolve_project_type
from worker.ai.schemas import ProjectExtraction, TechnologyMatch
from worker.jobs import analysis_reground


@pytest.mark.parametrize(
    ("title", "model_type", "expected"),
    [
        # Real titles from the 2026-10-30 audit, with what qwen3.5:9b answered.
        ("2026 대한민국 안전산업 박람회 전시 기획 용역", "AI_ML", "OTHER"),
        ("소상공인 AI+ 페스타 행사 기획·운영 대행 용역", "AI_ML", "OTHER"),
        ("대내 생성형 AI 서비스 구축 사업 감리 용역", "AI_ML", "CONSULTING"),
        ("안전교육시스템(LMS) 재구축 ISMP 수립 용역", "SYSTEM_BUILD", "CONSULTING"),
        ("2027년 공간정보시스템(누리맵) 통합유지관리 용역", "SYSTEM_BUILD", "MAINTENANCE"),
        ("지능공간정보플랫폼 고도화 구축 용역", "AI_ML", "SYSTEM_BUILD"),
        ("개인정보 노출 및 불법유통 대응서비스 운영", "AI_ML", "OTHER"),
        # Model answers that stand.
        ("AI 적용 비축사업 통합정보시스템 고도화 용역", "AI_ML", "AI_ML"),
        ("강원아이로(AI-ro) 운영 및 시스템 고도화", "AI_ML", "AI_ML"),
        ("화폐본부 차량관제 시스템 구축 용역", "SYSTEM_BUILD", "SYSTEM_BUILD"),
        # 구축 + 유지관리 is not pure maintenance.
        ("통합플랫폼 구축 및 유지관리", "SYSTEM_BUILD", "SYSTEM_BUILD"),
        # Review 2026-10-31: an event word next to a system build is not an event.
        ("WTA 사이버연수원 클라우드 서비스 전환 2차 사업", "SYSTEM_BUILD", "SYSTEM_BUILD"),
        ("2026진주남강유등축제 AI플랫폼 개발 및 키오스크 운영 용역", "AI_ML", "AI_ML"),
        ("차세대 시스템 구축 이행사업", "SYSTEM_BUILD", "SYSTEM_BUILD"),
        ("회의실·세미나실 영상장비 교체", "INFRASTRUCTURE", "INFRASTRUCTURE"),
        (
            "2026년 대한민국 안전산업박람회 부스 전시기획, 제작 및 설치 용역",
            "SYSTEM_BUILD",
            "OTHER",
        ),
        # AI-prefixed acronyms are AI.
        ("AIoT 스마트플러그 서비스 관리 용역", "AI_ML", "AI_ML"),
        ("KAIST 정보보호시스템 고도화", "AI_ML", "SYSTEM_BUILD"),
    ],
)
def test_resolve_project_type(title, model_type, expected):
    assert resolve_project_type(title, model_type) == expected


def test_ai_inside_a_latin_word_is_not_ai():
    assert resolve_project_type("MAIN 서버 구축", "AI_ML") == "SYSTEM_BUILD"
    assert resolve_project_type("Aim 서버 구축", "AI_ML") == "SYSTEM_BUILD"


def _extraction(**fields) -> ProjectExtraction:
    return ProjectExtraction(project_type="SYSTEM_BUILD", summary="요약", **fields)


SOURCE = "공고명: GIS 기반 ISMS-P 인증 대응 시스템 구축\n발주기관: 테스트기관"


def test_drops_values_the_source_never_states():
    grounded = ground_extraction(
        _extraction(
            technologies=[
                TechnologyMatch(name="GIS", confidence=0.9, evidence="공고명"),
                TechnologyMatch(name="Java", confidence=0.6, evidence="일반적으로 사용"),
            ],
            required_qualifications=["SW사업자 등록", "ISMS-P 인증"],
            min_experience_years=3,
            requirements=["유사사업 수행실적"],
            risks=["일정 촉박"],
            required_roles=["PM"],
        ),
        title="GIS 기반 ISMS-P 인증 대응 시스템 구축",
        source_text=SOURCE,
    )
    assert [t.name for t in grounded.technologies] == ["GIS"]
    # The title names what is delivered, not what the bidder must hold.
    assert grounded.required_qualifications == []
    assert grounded.min_experience_years is None
    assert grounded.requirements == []
    assert grounded.risks == []
    assert grounded.required_roles == []
    assert grounded.summary == "요약"


def test_qualification_kept_only_when_the_bidder_must_hold_it():
    grounded = ground_extraction(
        _extraction(required_qualifications=["ISMS-P 인증", "인증"]),
        title="x",
        source_text="공고명: ISMS-P 인증 보유 업체 대상 보안관제",
    )
    assert grounded.required_qualifications == ["ISMS-P 인증"]


def test_short_latin_technology_names_need_a_word_boundary():
    grounded = ground_extraction(
        _extraction(
            technologies=[
                TechnologyMatch(name="Go", confidence=0.5, evidence="x"),
                TechnologyMatch(name="Java", confidence=0.5, evidence="x"),
                TechnologyMatch(name="ERP", confidence=0.5, evidence="x"),
            ]
        ),
        title="x",
        source_text="공고명: Google 연동 JavaScript 화면 및 erp 개선",
    )
    assert [t.name for t in grounded.technologies] == ["ERP"]


def test_qualification_must_name_a_qualification():
    # Seen live: "재공고" came back as a required qualification.
    grounded = ground_extraction(
        _extraction(required_qualifications=["재공고", ""]),
        title="포털 개선사업(재공고)",
        source_text="공고명: 포털 개선사업(재공고)",
    )
    assert grounded.required_qualifications == []


def test_experience_kept_only_when_stated_and_not_a_year():
    stated = ground_extraction(
        _extraction(min_experience_years=3),
        title="x",
        source_text="공고명: 유사사업 수행실적 3년 이상 업체 시스템 구축",
    )
    assert stated.min_experience_years == 3
    contract_term = ground_extraction(
        _extraction(min_experience_years=3),
        title="x",
        source_text="공고명: Simcenter 3D 유지보수(3년)",
    )
    assert contract_term.min_experience_years is None
    year_tail = ground_extraction(
        _extraction(min_experience_years=8),
        title="x",
        source_text="공고명: 2027~2028년 시스템 유지관리",
    )
    assert year_tail.min_experience_years is None


def test_reground_row_changes_only_lists_changed_columns():
    row = {
        "id": "a1",
        "opportunity_id": "o1",
        "project_type": "AI_ML",
        "technologies": [{"name": "Python", "confidence": 0.7, "evidence": "추정"}],
        "required_roles": [],
        "requirements": [],
        "risks": [],
        "min_experience_years": None,
        "required_qualifications": ["SW사업자 등록"],
        "opportunity": {
            "title": "AI 기반 학습 플랫폼 감리 용역",
            "organization": "테스트기관",
            "demand_organization": None,
            "budget_amount": None,
            "procurement_category": None,
        },
    }
    assert analysis_reground.row_changes(row) == {
        "project_type": "CONSULTING",
        "technologies": [],
        "required_qualifications": [],
    }


def test_reground_row_without_title_is_an_error():
    with pytest.raises(ValueError):
        analysis_reground.row_changes({"id": "a1", "project_type": "OTHER", "opportunity": None})


def test_reground_dry_run_writes_nothing(monkeypatch):
    rows = [
        {
            "id": "a1",
            "project_type": "AI_ML",
            "opportunity": {"title": "AI 페스타 행사 운영"},
        },
        {"id": "a2", "project_type": "OTHER", "opportunity": {"title": "AI 페스타 행사 운영"}},
    ]
    writes = []
    monkeypatch.setattr(
        analysis_reground.project_analyses, "fetch_success_analyses_for_reground", lambda: rows
    )
    monkeypatch.setattr(
        analysis_reground.project_analyses,
        "update_analysis_fields",
        lambda *args: writes.append(args),
    )
    counts = analysis_reground.run(dry_run=True)
    assert (counts["rows"], counts["unchanged"], counts["written"]) == (1, 1, 0)
    assert writes == []
    counts = analysis_reground.run()
    assert counts["written"] == 1
    assert writes == [("a1", {"project_type": "OTHER"})]


def test_reground_uses_the_model_output_and_restores_what_a_rule_overrode():
    # The first 2026-10-31 rules turned this into OTHER; the stored column says OTHER, but
    # the model's own answer (model_output) is what gets re-grounded.
    row = {
        "id": "a1",
        "project_type": "OTHER",
        "technologies": [],
        "required_roles": [],
        "requirements": [],
        "risks": [],
        "min_experience_years": None,
        "required_qualifications": [],
        "model_output": {
            "project_type": "SYSTEM_BUILD",
            "technologies": [{"name": "클라우드", "confidence": 0.8, "evidence": "공고명"}],
            "required_qualifications": ["SW사업자 등록"],
            "summary": "요약",
        },
        "opportunity": {"title": "WTA 사이버연수원 클라우드 서비스 전환 2차 사업"},
    }
    assert analysis_reground.row_changes(row) == {
        "project_type": "SYSTEM_BUILD",
        "technologies": [{"name": "클라우드", "confidence": 0.8, "evidence": "공고명"}],
    }
