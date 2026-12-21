"""Reviewed products, business units and member firms with separate input rows.

These rules attach labels to a current posting without changing its employer,
creating another job, or expanding an entire board into every team.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Scope:
    employer: str
    prefix: str
    label: str
    seed: str
    field: str
    match: re.Pattern
    exact_url: bool = False


_RULES = defaultdict(list)


def _add(source, employer, prefix, label, seed, expression, field="title", *, exact_url=False):
    _RULES[source].append(Scope(employer, prefix, label, seed, field, re.compile(expression, re.I), exact_url))


# Business unit is distinct from Block's multi-brand and job-family fields.
_add("static:atlassian", "Atlassian", "https://www.atlassian.com/company/careers/details/",
     "Jira Software", "https://www.atlassian.com/software/jira", r"\bJira(?: Search| Software)?$")
for _trello in ("Trello", "Trello (Atlassian)"):
    _add("static:atlassian", "Atlassian", "https://www.atlassian.com/company/careers/details/",
         _trello, "https://trello.com", r"\bTrello\b")
_add("static:atlassian", "Atlassian", "https://www.atlassian.com/company/careers/details/",
     "Bitbucket", "https://bitbucket.org", r"\bBitbucket\b")
_add("greenhouse:block", "Square (Block)", "https://block.xyz/careers/jobs/",
     "Square (Block Inc.)", "https://squareup.com", r"^Square$", "department")
_add("greenhouse:deliveroo", "Deliveroo", "https://job-boards.greenhouse.io/deliveroo/jobs/",
     "Deliveroo Tech", "https://careers.deliveroo.co.uk",
     r"^(?:(?:Enterprise )?Software Engineering|Machine Learning Engineering|Data Science|IT Infrastructure)$",
     "department")
_add("greenhouse:ocadogroup", "Ocado Group", "https://careers.ocadogroup.com/jobs/details?gh_jid=",
     "Ocado Technology", "https://careers.ocadogroup.com", r"^Ocado Technology$", "department")
_add("greenhouse:elastic", "Elastic", "https://jobs.elastic.co/jobs?gh_jid=",
     "Elastic Cloud", "https://www.elastic.co/careers", r"\b(?:Elastic|Self Service) Cloud\b")
_add("greenhouse:elastic", "Elastic", "https://jobs.elastic.co/jobs?gh_jid=",
     "Elastic Security", "https://www.elastic.co/security",
     r"\b(?:Elastic Security|Endpoint Security & XDR|Security Solutions|Security Research Engineer|"
     r"Security Solutions Architect|EDR Workflows - Security)\b")
_add("workday:cisco", "Cisco", "https://cisco.wd5.myworkdayjobs.com/Cisco_Careers/job/",
     "Duo Security (Cisco)", "https://duo.com", r"\bDuo Security\b|Identity Security \(Duo\)")
_add("workday:crowe", "Crowe", "https://crowe.wd12.myworkdayjobs.com/External_Careers/job/",
     "Crowe (Tech Services)", "https://www.crowe.com",
     r"\b(?:Technology Risk|Technology Consulting|Technology Services)\b")
_add("oracle:iawmqy", "Dell Technologies", "https://iawmqy.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/",
     "Dell Technologies (Services)", "https://www.dell.com",
     r"\b(?:Services Project/Program Management|Account Management Services|Professional Services)\b")
_add("oracle:ejgk", "KPMG", "https://ejgk.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_3/job/",
     "KPMG Advisory Services", "https://home.kpmg", r"\b(?:Accounting Advisory|Advisory Services)\b")
for _source, _prefix in (
        ("static:deloitte-usi", "https://usijobs.deloitte.com/en_US/careersUSI/JobDetail/"),
        ("static:deloitte-us", "https://apply.deloitte.com/en_US/careers/JobDetail/"),
        ("smartrecruiters:Deloitte6", "https://jobs.smartrecruiters.com/Deloitte6/")):
    _add(_source, "Deloitte", _prefix, "Deloitte (consulting & tech)", "https://www.deloitte.com",
         r"\b(?:Consulting|Consultant)\b(?=.*\b(?:SAP|AI&E|OpenShift|Cyber|Salesforce|Technology)\b)|"
         r"\b(?:SAP|Salesforce|Technology)\b.*\bConsultant\b")
_add("static:acko", "ACKO", "https://careers.kula.ai/acko/",
     "Acko Insurance", "https://acko.com", r"\b(?:OPD|Health|Motor) Claims\b|Group Health & Personal Accident")
_add("static:acko", "ACKO", "https://careers.kula.ai/acko/",
     "Acko Tech", "https://www.acko.com/careers",
     r"\b(?:InfoSec Analyst|Technical Program Manager|Software Engineer|Data Engineer)\b")
_add("ashby:Superhuman Platform Inc", "Superhuman", "https://jobs.ashbyhq.com/Superhuman%20Platform%20Inc/",
     "Coda", "https://coda.io/careers", r", Superhuman Docs$")
_add("workable:keywords-intl1", "Keywords Studios", "https://apply.workable.com/j/",
     "Helpshift", "https://helpshift.com", r"^Helpshift$", "department")
_add("static:saviant", "Saviant Consulting", "https://www.saviantconsulting.com/current-openings/",
     "Saviant Tech", "https://www.saviantconsulting.com", r"^Solution Engineer$")

# The supplied global network has regional member-firm boards. Keep the
# member name on each job, and limit the consulting view separately.
for _source, _country, _prefix in (
        ("workday:ukgrantt", "UK", "https://ukgrantt.wd3.myworkdayjobs.com/CareersGrantThornton/job/"),
        ("workday:grantthorntonaus", "Australia", "https://grantthorntonaus.wd105.myworkdayjobs.com/GTA/job/"),
        ("recruitee:grantthorntonaustria", "Austria", "https://grantthorntonaustria.recruitee.com/o/"),
        ("oracle:ehzq", "US", "https://ehzq.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_4/job/")):
    _add(_source, "Grant Thornton " + _country, _prefix, "Grant Thornton", "https://www.grantthornton.global", r"\S")
    _add(_source, "Grant Thornton " + _country, _prefix, "Grant Thornton (Tech & Consulting)",
         "https://www.grantthornton.global", r"\b(?:Technology Consulting|Enterprise Technology|"
         r"Oracle Solution Architect|Technology Advisory|Technology Risk|Technology Consultant)\b")


# Product names in a search response can appear only in the requirements.
# Restrict matches to reviewed tenants and explicit product or service titles.
_add("workday:redhat", "Red Hat", "https://redhat.wd5.myworkdayjobs.com/jobs/job/",
     "Ansible (Red Hat)", "https://www.ansible.com", r"\bAnsible\b")
_add("workday:broadcom", "Broadcom", "https://broadcom.wd1.myworkdayjobs.com/External_Career/job/",
     "VMware", "https://careers.vmware.com", r"\bVMware (?:vSphere|Cloud Foundation|Tanzu)\b")
_add("workday:broadcom", "Broadcom", "https://broadcom.wd1.myworkdayjobs.com/External_Career/job/",
     "VMware Tanzu", "https://careers.vmware.com", r"\bVMware Tanzu\b")
_add("workday:tencent", "Tencent", "https://tencent.wd1.myworkdayjobs.com/Tencent_Careers/job/",
     "Tencent Games", "https://www.tencentgames.com",
     r"\b(?:PUBG MOBILE|PUBGM|Tencent Games|TiMi Studio|Level Infinite|Game Research & Development|"
     r"Game Backend Development|Game Designer|Casual Games Studio)\b|^PUBGM")
_add("smartrecruiters:SAPITBusinessSysteme", "SAP", "https://jobs.smartrecruiters.com/SAPITBusinessSysteme/",
     "SAP SE (Services/Consulting)", "https://www.sap.com",
     r"\b(?:Consultant|Consulting|Application Services|Professional Services)\b")
for _src, _employer, _path in (
        ("workday:salesforce", "Salesforce", "https://salesforce.wd12.myworkdayjobs.com/External_Career_Site/job/"),
        ("workday:salesforce.mulesoft", "MuleSoft", "https://salesforce.wd12.myworkdayjobs.com/Mulesoft_Careersite/job/"),
        ("himalayas:salesforce", "Salesforce", "https://himalayas.app/companies/salesforce/jobs/")):
    _add(_src, _employer, _path, "Informatica", "https://www.informatica.com",
         r"\b(?:Informatica (?:Cloud|Sales|Account)|MuleSoft\s*[,/+&]\s*Informatica|Informatica\s*\+\s*MuleSoft)\b")
# The legal employer was confirmed in the individual detail, not inferred
# from consulting as a job family across Deloitte member firms.
for _detail in ("IFS-Cloud-Solution-Architect/350292", "Workday-HCM-Functional-Senior-Consultant/350288",
                "Delivery-Management-Engineer-III/350274"):
    _add("static:deloitte-us", "Deloitte", "https://apply.deloitte.com/en_US/careers/JobDetail/" + _detail,
         "Deloitte Consulting LLP (Services)", "https://www.deloitte.com", r"^US E-Consulting Services\b")


# These seven Airbnb Hotels descriptions explicitly assign work on HotelTonight
# accounts. Other Hotels roles merely mention the organization in the introduction.
for _id, _title in (
        ("8260061", "Market Manager"), ("8502033", "Market Manager, Hotels"),
        *((key, "Senior Key Accounts Manager")
          for key in ("8382875", "8383026", "8383084", "8383070", "8383090"))):
    _add("greenhouse:airbnb", "Airbnb", f"https://careers.airbnb.com/positions/{_id}?gh_jid={_id}",
         "HotelTonight", "https://hoteltonight.com", "^" + re.escape(_title) + "$", exact_url=True)


def owners(row, registry, tenants):
    """Require the approved parent tenant, literal job URL prefix and original company seed."""
    source = row["source"]
    return {rule.label for rule in _RULES.get(source, ())
            if row["company"] == rule.employer and tenants.get(source) == rule.employer
            and (row["url"] == rule.prefix if rule.exact_url else (row["url"] or "").startswith(rule.prefix))
            and registry.get(rule.label, {}).get("url") == rule.seed
            and rule.match.search((row[rule.field] or "").strip())}
