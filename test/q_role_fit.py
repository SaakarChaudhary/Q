"""Synthetic, offline checks for the standalone role ranker."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work"))
from role_fit import rank

profile = dict(roles=["Data Analyst"], locations=["India"], work_mode="Remote only",
               skills="SQL, Excel", years_experience=3)
cv = "Built dashboards in Power BI and SQL for operations."
job = dict(title="Data Analyst", location="Remote, India", employer="Acme",
           description="SQL required. Excel preferred.", remote=True, url="https://example.org/1")


def check(bucket, *, p=profile, evidence=cv, exception=False, **changes):
    result = rank(p, evidence, [{**job, **changes}], employer="ACME", exception=exception)
    assert json.loads(json.dumps(result)) == result
    assert set(result) == {"selected", "ask", "skipped"}
    assert sum(map(len, result.values())) == 1 and result[bucket], result
    row = result[bucket][0]
    assert set(row) >= {"title", "url", "location", "reason"} and row["reason"]
    return row["reason"].lower()


assert "sql" in check("selected")
assert "transferable" in check("selected", title="Insights Specialist", description="SQL, PowerBI and dashboards")
check("selected", p={}, evidence="Software Engineer at a startup", title="Software Engineer", description="")
check("ask", p={"roles": ["Data Analyst"]}, evidence="", description="")
check("ask", title="Reporting Analyst", description="Excel")
check("skipped", title="Nurse", description="Patient care")
check("skipped", employer="Acme Labs")
check("skipped", url="")
check("ask", remote=False)
office = dict(location="Mumbai, India", remote=False)
check("skipped", **office)
check("selected", exception=True, **office)
check("skipped", exception=True, location="London, UK", remote=False)
check("skipped", exception=True, location="US only")
check("ask", exception=True, description="Hybrid, three days in office")
check("ask", description="Must be based in Canada")
check("ask", title="Senior Data Analyst")
check("skipped", description="5+ years of experience required", exception=True)
check("skipped", description="4–7 years in analytics")
check("selected", description="5 years preferred. SQL required.")
check("ask", description="Python and SQL required")
check("selected", description="Python or SQL required")
check("skipped", p=dict(profile, unsupported_skills=["Python"]), description="Must have Python")
check("ask", p=dict(profile, unsupported_skills=["SQL"]))
check("ask", evidence="No experience with SQL.")
check("ask", evidence="7 years of experience overall.")
check("ask", description="Java required", evidence="JavaScript")
check("selected", description="Python optional. SQL required.")
check("skipped", title="Accountant", description="Payroll", exception=True)

jobs = [dict(job, title="Reporting Analyst", description="SQL and Excel", url="https://example.org/2"),
        job, job, dict(job, url="https://example.org/3")]
original = json.dumps(jobs)
result = rank(profile, cv, jobs)
assert [j["url"][-1] for j in result["selected"]] == ["1", "3"], result
assert result == rank(profile, cv, jobs) and original == json.dumps(jobs)
assert len(result["skipped"]) == 1 and not rank(profile, cv, jobs, limit=0)["selected"]
check("ask", title="Nurse", description="SQL, Excel, Power BI")
check("ask", title="Python Developer", description="SQL, Excel")
check("ask", description="Python required, SQL preferred")
check("skipped", description="Remote US only", exception=True)
check("selected", title="BI Analyst", description="SQL and Power BI", p={}, evidence=cv)
check("selected", title="Frontend Developer", description="React.js, TypeScript",
      p={}, evidence="Shipped web apps with React and Typescript")
check("ask", title="Senior Data Analyst", p=dict(profile, years_experience=1),
      evidence="Senior Data Analyst")
conflicting = rank(profile, cv, [job, dict(job, **office)])
assert not conflicting["selected"] and conflicting["ask"]
print("PASS offline role fit, exclusions, uncertainty and stable ranking")
