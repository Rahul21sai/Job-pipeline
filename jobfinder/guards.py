"""Verification between the master resume and the model's tailored output.

The master prompt tells the model "never fabricate experience". That is an
instruction with no enforcement. These guards are the enforcement.

Ordered by how much damage the failure causes:

  fabrication  — a claim in the tailored resume that is not in the master.
                 Blocking. Defending an invented "Kubernetes" or "5 years" in a
                 tech screen is the worst outcome this tool could produce.
  structure    — the model silently dropped an environment or macro. Blocking,
                 and cheaper to catch here than by reading a failed compile log.
  length       — output outgrew the master and will spill onto a second page.
  page_count   — it actually did.
  ats_text     — ligature glyphs that break exact-match keyword parsing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import latex


#: What each guard is called when a person reads it. `name` is an identifier -
#: it is stored, compared and tested against - so it stays a slug, and this maps
#: it for display. It lives here rather than in web.py because the CLI prints
#: the same results, and two copies of this table is how the web page ends up
#: calling something "Page count" that `jf tailor` calls "page_count".
IN_WORDS = {
    "fabrication": "Nothing invented",
    "structure":   "Layout intact",
    "length":      "Fits the page",
    "page_count":  "Still one page",
    "ats_text":    "Readable by scanners",
    "ats_parse":   "Parses like a resume",
}


def in_words(name: str) -> str:
    """Display name for a guard. Unknown names degrade to the slug, readably.

    A guard added without a line in IN_WORDS must still render, and rendering it
    as "page count" beats rendering nothing or raising in a results panel.
    """
    key = str(name or "").strip()
    return IN_WORDS.get(key, key.replace("_", " ").strip() or "unnamed check")


@dataclass
class GuardResult:
    name: str
    passed: bool
    blocking: bool = True
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return self.blocking and not self.passed

    @property
    def label(self) -> str:
        """`name` in words, for anything a person reads."""
        return in_words(self.name)


# ── Fabrication ──────────────────────────────────────────────────────────────
# Words that get capitalised for grammatical reasons or are ordinary resume
# vocabulary. Without this list every reworded bullet trips the guard.
COMMON_WORDS = {
    # articles, pronouns, connectives, prepositions
    "a", "an", "and", "as", "at", "be", "been", "both", "but", "by", "for",
    "from", "he", "her", "his", "i", "if", "in", "into", "is", "it", "its",
    "my", "of", "on", "or", "our", "over", "she", "that", "the", "their",
    "them", "they", "this", "through", "to", "under", "up", "was", "we",
    "were", "when", "where", "which", "while", "who", "with", "within",
    "across", "after", "before", "during", "not", "no", "than", "then",
    "there", "these", "those", "via", "using", "used", "use", "also", "each",
    "per", "plus", "you", "your", "all", "any", "more", "most", "new", "now",
    # resume verbs (past and present)
    "achieved", "adapted", "added", "addressed", "adopted", "advanced",
    "analysed", "analyzed", "applied", "architected", "assembled", "assessed",
    "audited", "authored", "automated", "balanced", "benchmarked", "boosted",
    "bridged", "broadened", "build", "built", "championed", "changed",
    "collaborated", "combined", "completed", "composed", "conducted",
    "configured", "connected", "consolidated", "constructed", "contributed",
    "converted", "coordinated", "created", "cut", "debugged", "decreased",
    "defined", "delivered", "demonstrated", "deployed", "designed",
    "developed", "devised", "diagnosed", "directed", "documented", "doubled",
    "drove", "earned", "eliminated", "enabled", "engineered", "enhanced",
    "ensured", "established", "evaluated", "executed", "expanded",
    "extended", "facilitated", "finished", "fixed", "focused", "forged",
    "formed", "founded", "generated", "grew", "guided", "handled", "hardened",
    "headed", "helped", "identified", "implemented", "improved", "increased",
    "influenced", "informed", "initiated", "innovated", "instituted",
    "integrated", "introduced", "invented", "investigated", "launched", "led",
    "leveraged", "maintained", "managed", "mapped", "measured", "mentored",
    "migrated", "minimised", "minimized", "modelled", "modeled", "modernised",
    "modernized", "monitored", "negotiated", "observed", "operated",
    "optimised", "optimized", "orchestrated", "organised", "organized",
    "overhauled", "owned", "partnered", "performed", "pioneered", "placed",
    "planned", "prepared", "presented", "prevented", "prioritised",
    "prioritized", "produced", "programmed", "promoted", "proposed",
    "prototyped", "provided", "published", "ran", "rearchitected", "rebuilt",
    "received", "reduced", "refactored", "refined", "released", "removed",
    "reorganised", "reorganized", "replaced", "reported", "researched",
    "resolved", "restructured", "revamped", "reviewed", "revised", "scaled",
    "scoped", "secured", "selected", "shaped", "shipped", "simplified",
    "solved", "sourced", "spearheaded", "specified", "standardised",
    "standardized", "streamlined", "strengthened", "structured", "studied",
    "supported", "surfaced", "sustained", "targeted", "taught", "tested",
    "tracked", "trained", "transformed", "translated", "tuned", "unified",
    "upgraded", "validated", "verified", "wrote",
    # generic resume nouns
    "team", "teams", "engineer", "engineers", "engineering", "developer",
    "developers", "development", "software", "systems", "system", "service",
    "services", "platform", "platforms", "product", "products", "project",
    "projects", "code", "codebase", "data", "design", "quality", "testing",
    "tests", "test", "performance", "production", "scale", "reliability",
    "latency", "throughput", "experience", "impact", "results", "summary",
    "skills", "education", "achievements", "leadership", "certifications",
    "languages", "tools", "databases", "cloud", "backend", "frontend",
    "full-stack", "fullstack", "api", "apis", "web", "mobile", "internal",
    "external", "cross-functional", "end-to-end", "real-time", "open-source",
    "workflows", "workflow", "components", "component", "pipeline",
    "pipelines", "features", "feature", "users", "user", "customer",
    "customers", "business", "technical", "solutions", "solution",
    "applications", "application", "architecture", "infrastructure",
    "automation", "integration", "integrations", "deployment", "monitoring",
    "documentation", "requirements", "stakeholders", "agile", "scrum",
    "present", "remote", "onsite", "hybrid", "independent", "contributor",
    "lead", "senior", "junior", "intern", "internship", "role", "roles",
    "company", "companies", "industry", "research", "researcher", "award",
    "awards", "certified", "certification", "hackathon", "hackathons",
    "place", "edition", "challenge", "sprint", "sprints", "students",
    "workshops", "community", "events", "society", "institute", "university",
    "college", "school", "bachelor", "master", "degree", "specialization",
    "specialisation", "science", "computer", "technology", "best", "paper",
    "chapter", "book",
    # modifiers that form hyphenated compounds: production-grade,
    # customer-facing, backend-focused. Without these every reworded bullet
    # trips the guard and it gets bypassed on every run.
    "facing", "grade", "driven", "based", "level", "ready", "oriented",
    "centric", "aware", "friendly", "critical", "sensitive", "intensive",
    "native", "agnostic", "specific", "related", "minded", "savvy", "first",
    "high", "low", "mid", "deep", "cross", "multi", "single", "real", "self",
    "well", "long", "short", "large", "small", "fast", "slow", "heavy",
    "light", "wide", "side", "free", "rich", "safe", "clean", "core", "key",
    "main", "top", "strong", "robust", "reliable", "scalable", "secure",
    "modern", "legacy", "global", "local", "public", "private", "shared",
    "common", "custom", "dynamic", "static", "complex", "simple", "efficient",
    "effective", "seamless", "smooth", "stable", "flexible", "modular",
    "reusable", "maintainable", "testable", "resilient", "distributed",
    "concurrent", "parallel", "event", "message", "queue", "batch", "stream",
    "streaming", "hands", "grained", "fine", "coarse", "zero", "downtime",
    "hosted", "managed", "deployed", "instrumented", "orchestrated",
    "sourced", "party", "third", "second", "class", "purpose",
    "built", "made", "written", "backed", "powered", "enabled", "assisted",
    "informed", "aligned", "compliant", "graded", "tiered",
    "layered", "stack", "end", "time", "world", "day", "week", "month",
    "year", "quarter", "term", "value", "cost", "risk", "effort", "detail",
    "review", "reviews", "prototype", "systematic", "methodical", "rigorous",
    "iterative", "incremental", "measurable", "repeatable", "consistent",
    "thorough", "careful", "deliberate", "pragmatic", "ownership",
    "collaboration", "communication", "mentorship", "delivery", "operations",
    "evaluation", "benchmark", "benchmarks", "metric", "metrics", "outcome",
    "outcomes", "insight", "insights", "context", "constraint",
    "constraints", "tradeoff", "tradeoffs", "trade", "off",
    "forward", "backward", "upstream", "downstream", "inbound",
    "outbound", "client", "vendor", "partner", "enterprise", "startup",
    "consumer", "planning", "scope", "analyzer", "analyser", "generator",
    "ticket", "tickets", "minutes", "hours", "estate", "traffic",
}


def _split_compound(tok: str) -> list[str]:
    return [p for p in re.split(r"[-/_.]", tok) if p]


# Inflections, so the word list can hold one form per word instead of six.
# "systematically" resolves to "systematic"; "prototype" to "prototyped".
_SUFFIXES = ("ically", "ally", "ly", "ing", "ed", "es", "s", "ations",
             "ation", "tions", "tion", "sions", "sion", "ments", "ment",
             "ness", "ities", "ity", "ies", "ers", "er", "ors", "or",
             "ives", "ive", "able", "ible", "al")


def is_common_word(word: str) -> bool:
    """Ordinary English, allowing for inflection.

    Without this, the word list needs every form of every word and the guard
    fails on whichever one the model happens to pick. Real misses found on live
    runs: "systematically", "code-review", "prototype-to-production".
    """
    lowered = word.lower()
    if lowered in COMMON_WORDS:
        return True
    for suffix in _SUFFIXES:
        if not lowered.endswith(suffix):
            continue
        stem = lowered[: -len(suffix)]
        if len(stem) < 3:
            continue
        for candidate in (stem, stem + "e", stem + "y",
                          stem + "le",   # measurably -> measurable
                          stem + "ed",
                          stem[:-1] + "y" if stem.endswith("i") else stem,
                          stem[:-1] if len(stem) > 3
                          and stem[-1] == stem[-2] else stem):
            if candidate in COMMON_WORDS:
                return True
    # The reverse direction: the list holds an inflected form of this stem.
    return any(lowered + tail in COMMON_WORDS
               for tail in ("d", "ed", "s", "es", "ing", "e", "al", "ic"))


def _parts_all_common(tok: str) -> bool:
    """True for hyphenated or slashed compounds built entirely from ordinary
    words: production-grade, customer-facing, code-review. Keeps scikit-learn
    and CI/CD flagged, because those parts are not ordinary English."""
    parts = _split_compound(tok)
    if len(parts) < 2:
        return False
    return all(is_common_word(p) for p in parts)


# Technology names that are shaped exactly like ordinary capitalised words, so
# no amount of form analysis can distinguish them from the first word of a
# sentence. A finite, slowly-changing list closes that gap decisively; without
# it, an invented "Kubernetes" would only be caught when the job description
# happened to mention Kubernetes.
KNOWN_TECHNOLOGIES = {
    # languages and runtimes
    "kotlin", "scala", "clojure", "erlang", "elixir", "haskell", "ocaml",
    "golang", "rust", "swift", "dart", "julia", "perl", "ruby", "groovy",
    "lua", "fortran", "cobol", "assembly", "solidity", "zig", "deno", "bun",
    "node", "jvm", "wasm", "webassembly",
    # orchestration, infra, cloud
    "kubernetes", "docker", "podman", "terraform", "ansible", "puppet", "chef",
    "vagrant", "helm", "istio", "envoy", "consul", "nomad", "vault",
    "openshift", "rancher", "cloudformation", "pulumi", "packer", "serverless",
    "lambda", "fargate", "eks", "gke", "aks", "azure", "gcp", "heroku",
    "netlify", "vercel", "cloudflare", "digitalocean", "linode", "openstack",
    "nginx", "apache", "tomcat", "jetty", "caddy", "traefik", "haproxy",
    # data stores and streaming
    "postgres", "postgresql", "mysql", "mariadb", "sqlite", "oracle",
    "cassandra", "scylla", "dynamodb", "cosmosdb", "firestore", "couchbase",
    "couchdb", "redis", "memcached", "elasticsearch", "opensearch", "solr",
    "clickhouse", "druid", "pinot", "snowflake", "redshift", "bigquery",
    "databricks", "hive", "presto", "trino", "duckdb", "neo4j", "dgraph",
    "influxdb", "timescale", "kafka", "pulsar", "rabbitmq", "activemq",
    "nats", "zeromq", "sqs", "kinesis", "flink", "storm", "beam", "airflow",
    "dagster", "prefect", "dbt", "spark", "hadoop", "mapreduce", "luigi",
    "pinecone", "weaviate", "qdrant", "milvus", "chroma", "faiss", "lancedb",
    # ml / ai
    "pytorch", "tensorflow", "keras", "jax", "flax", "sklearn", "xgboost",
    "lightgbm", "catboost", "huggingface", "transformers", "langchain",
    "scikit", "statsmodels", "nltk", "spacy", "gensim", "prophet",
    "ray", "horovod", "deepspeed", "peft", "trl", "wandb", "comet",
    "llamaindex", "langgraph", "ollama", "vllm", "onnx", "mlflow", "kubeflow",
    "sagemaker", "vertex", "bedrock", "openai", "anthropic", "cohere",
    "mistral", "llama", "gemini", "bert", "resnet", "yolo", "opencv",
    "numpy", "pandas", "polars", "scipy", "matplotlib", "seaborn", "plotly",
    "jupyter", "colab", "anaconda", "airbyte", "fivetran",
    # web and app frameworks
    "django", "flask", "fastapi", "tornado", "sanic", "rails", "sinatra",
    "laravel", "symfony", "spring", "springboot", "quarkus", "micronaut",
    "dropwizard", "vertx", "express", "koa", "nest", "nestjs", "hapi",
    "react", "angular", "vue", "svelte", "solid", "preact", "ember",
    "backbone", "jquery", "nextjs", "nuxt", "remix", "gatsby", "astro",
    "vite", "webpack", "rollup", "parcel", "esbuild", "babel", "turbopack",
    "tailwind", "bootstrap", "bulma", "chakra", "mui", "sass", "less",
    "graphql", "apollo", "relay", "trpc", "grpc", "protobuf", "thrift",
    "avro", "swagger", "openapi", "soap", "webrtc", "websocket",
    "electron", "tauri", "flutter", "ionic", "cordova", "xamarin",
    "unity", "unreal", "godot", "threejs", "webgl", "blender",
    # devops, ci, observability, testing
    "jenkins", "teamcity", "bamboo", "circleci", "travis", "drone", "argocd",
    "flux", "spinnaker", "tekton", "gradle", "sbt", "bazel", "cmake",
    "prometheus", "grafana", "datadog", "splunk", "kibana", "logstash",
    "fluentd", "jaeger", "zipkin", "opentelemetry", "sentry", "newrelic",
    "dynatrace", "pagerduty", "nagios", "zabbix", "sonarqube",
    "junit", "testng", "mockito", "jest", "mocha", "chai", "jasmine",
    "karma", "cypress", "playwright", "selenium", "puppeteer", "appium",
    "pytest", "unittest", "rspec", "cucumber", "postman", "locust",
    "jmeter", "gatling", "wiremock", "testcontainers",
    # platforms, tools, protocols
    "kerberos", "oauth", "saml", "keycloak", "okta", "auth0", "ldap",
    "jira", "confluence", "bitbucket", "gitlab", "github", "gerrit",
    "subversion", "mercurial", "perforce", "artifactory", "sonatype",
    "kong", "apigee", "mulesoft", "zapier", "airtable", "salesforce",
    "workday", "servicenow", "sharepoint", "drupal", "wordpress", "magento",
    "shopify", "stripe", "twilio", "sendgrid", "mailchimp", "segment",
    "snowplow", "mixpanel", "amplitude", "looker", "tableau", "powerbi",
    "superset", "metabase", "quicksight", "alteryx", "informatica",
    "linux", "ubuntu", "debian", "centos", "fedora", "alpine",
    "windows", "macos", "android", "ios", "freebsd", "solaris",
    "bash", "zsh", "powershell", "makefile", "systemd", "cron",
}

# Shapes that only a technology or product name takes.
_ACRONYM_RE = re.compile(r"^[A-Z]{2,}$")
_HAS_DIGIT_OR_SYMBOL = re.compile(r"[0-9+#]")


def is_known_technology(token: str) -> bool:
    """Whether the token names a technology, allowing for compounds.

    scikit-learn matches on the "scikit" part; spring-boot on "spring".
    """
    lowered = token.strip("._-").lower()
    if lowered in KNOWN_TECHNOLOGIES:
        return True
    parts = _split_compound(lowered)
    return len(parts) > 1 and any(p in KNOWN_TECHNOLOGIES for p in parts)


def is_technology_shaped(token: str) -> bool:
    """Whether a token looks like a technology identifier rather than prose.

    TensorFlow, PostgreSQL, C++, Node.js, CI/CD, K8s, AWS all qualify.

    Two shapes deliberately do NOT qualify, because they are ambiguous:

    - A plain capitalised word. "Kubernetes" and "Systematically" are shaped
      identically, since any word can start a sentence.
    - A hyphenated compound. Hyphens are ordinary English ("customer-facing",
      "prototype-to-production") far more often than they are technology.

    Both fall through to the job-description gate in check_fabrication. Dots and
    slashes are kept as signals because English prose almost never uses them
    inside a word, while technologies routinely do.
    """
    bare = token.strip("._-")
    if not bare:
        return False
    if _ACRONYM_RE.match(bare):
        return True
    if _HAS_DIGIT_OR_SYMBOL.search(bare):
        return True
    if "." in bare or "/" in bare:
        return True
    return bool(re.search(r"[A-Z]", bare[1:]))


def _compound_is_covered(tok: str, known: set[str]) -> bool:
    """True when every part of a compound is either ordinary English or a term
    the master resume already claims.

    Observed on the first real run: the model wrote "Java-based",
    "LLM/ML" and "SQL/NoSQL". Java, LLM and ML are all in the master, so the
    first two introduce no new claim and must not be flagged. SQL/NoSQL still
    is, because "NoSQL" appears nowhere in the master — which is the correct
    call to surface for review rather than swallow.
    """
    parts = _split_compound(tok)
    if len(parts) < 2:
        return False
    return all(part.lower() in COMMON_WORDS or part.lower() in known
               for part in parts)


def expand_terms(terms: set[str]) -> set[str]:
    """A term's own compound parts also count as claimed.

    The master says "React.js" and "AI/ML", so it already claims React, AI and
    ML individually. Without this, a tailored "React-based" reads as a new term
    purely because the master spelled it with the .js suffix.
    """
    out = set(terms)
    for term in terms:
        parts = _split_compound(term)
        if len(parts) > 1:
            out.update(part.lower() for part in parts if len(part) > 1)
    return out


# A claim atom that looks quantitative. Includes bare years and percentages.
NUMBER_RE = re.compile(r"\d[\d,.]*\s*(?:%|\+|x|k|m|bn?)?", re.IGNORECASE)

# Candidate proper noun / technology token.
TERM_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[+#./\-_][A-Za-z0-9+#]+)*")


def _normalise_number(raw: str) -> str:
    return re.sub(r"[\s,]", "", raw).lower().rstrip(".")


def extract_numbers(text: str) -> set[str]:
    """Quantitative claims such as 12.5, 50+, 24, 2024, 90% or 6th."""
    return {_normalise_number(m.group()) for m in NUMBER_RE.finditer(text)
            if _normalise_number(m.group())}


def _is_candidate_term(tok: str) -> bool:
    """True if the token looks like a technology or proper noun rather than
    ordinary English."""
    if len(tok) < 2:
        return False
    if is_common_word(tok):
        return False
    if tok.isdigit():
        return False
    if _parts_all_common(tok):
        return False
    if is_technology_shaped(tok):
        return True
    # A compound with at least one part that is not ordinary English:
    # scikit-learn, next-auth. Compounds made only of common words already
    # exited above. Gated on the job description downstream.
    if len(_split_compound(tok)) > 1:
        return True
    # Plain initial-cap word not in the common list: Kubernetes, Django
    return tok[0].isupper()


def extract_terms(text: str) -> dict[str, str]:
    """Candidate technology and proper-noun tokens.

    Maps lowercase form -> first-seen original, because comparison wants the
    lowercase key but shape analysis needs the original casing.
    """
    out: dict[str, str] = {}
    for m in TERM_RE.finditer(text):
        tok = m.group().strip("._-")
        if _is_candidate_term(tok):
            out.setdefault(tok.lower(), tok)
    return out


def _number_covered(candidate: str, known: set[str]) -> bool:
    """A number is fine if the master states it, or states it without a
    trailing qualifier (800 vs 800+)."""
    if candidate in known:
        return True
    bare = candidate.rstrip("+%xkmbn")
    if bare and (bare in known or any(k.rstrip("+%xkmbn") == bare for k in known)):
        return True
    return False


def check_fabrication(
    master_tex: str,
    tailored_tex: str,
    company: str = "",
    role: str = "",
    allowlist: set[str] | None = None,
    jd_keywords: list[str] | None = None,
) -> GuardResult:
    """Flag claims present in the tailored resume but absent from the master.

    jd_keywords is Call 1's output. It gates plain capitalised words: a single
    capitalised token is shaped exactly like the first word of a sentence, so
    "Kubernetes" and "Systematically" are indistinguishable by shape alone. The
    realistic route by which an unearned skill enters a resume is the job
    description asking for it, so a plain word is only treated as a claim when
    the JD actually named it. Technology-shaped tokens (TensorFlow, C++, AWS)
    and known technology names (Kubernetes, Terraform) are always flagged.
    """
    master_text = latex.tex_to_text(master_tex)
    tailored_text = latex.tex_to_text(tailored_tex)

    allowed_terms = set(allowlist or set())
    # The target company and role legitimately appear in a tailored summary.
    for phrase in (company, role):
        for m in TERM_RE.finditer(phrase or ""):
            allowed_terms.add(m.group().strip("._-").lower())

    master_map = extract_terms(master_text)
    master_terms = set(master_map) | allowed_terms
    master_numbers = extract_numbers(master_text)

    jd_terms: set[str] = set()
    for keyword in jd_keywords or []:
        for m in TERM_RE.finditer(keyword):
            jd_terms.add(m.group().strip("._-").lower())

    tailored_map = extract_terms(tailored_text)
    # Compound coverage is checked against the expanded vocabulary, but the
    # reported set stays exact so a flagged term reads as the model wrote it.
    claimed = expand_terms(master_terms)

    new_terms: list[str] = []
    for lowered, original in sorted(tailored_map.items()):
        if lowered in master_terms:
            continue
        if _compound_is_covered(lowered, claimed):
            continue
        # Unambiguous technology: by form (TensorFlow, C++, CI/CD) or by name
        # (Kubernetes, Terraform, scikit-learn). Always a claim.
        if is_technology_shaped(original) or is_known_technology(original):
            new_terms.append(original)
            continue
        # Otherwise a plain word, indistinguishable in shape from the first
        # word of a sentence. Only a claim if the job description asked for it.
        parts = _split_compound(lowered)
        if lowered in jd_terms or any(p in jd_terms for p in parts):
            new_terms.append(original)

    new_numbers = sorted(
        n for n in extract_numbers(tailored_text)
        if not _number_covered(n, master_numbers)
    )

    problems = []
    problems += [f"new quantitative claim: {n}" for n in new_numbers]
    problems += [f"new term not in master: {t}" for t in new_terms]

    notes = []
    dropped = sorted(master_terms - set(tailored_map) - allowed_terms)
    if dropped:
        notes.append(f"{len(dropped)} master terms no longer present "
                     f"(expected when reordering): {', '.join(dropped[:12])}"
                     + (" ..." if len(dropped) > 12 else ""))

    return GuardResult("fabrication", not problems, True, problems, notes)


# ── Structure ────────────────────────────────────────────────────────────────
# Editable markup is limited to standard text presentation and literal escapes.
# Commands that consume structural arguments are compared with those arguments.
_TEX_TOKEN = re.compile(r"\\(?:[A-Za-z@]+|[\s\S]?)|%[^\n]*|[{}$&#^_~]")
_TEXT_WRAPPERS = {"textbf", "textit", "texttt", "textsc", "emph", "underline", "mbox"}
_TEXT_ARGUMENT_COMMANDS = {"resumeItem", "resumeSubItem"}
_TEXT_SYMBOLS = set(latex.SYMBOLS) - {r"\sep"}
_LAYOUT_BARE = {
    *(latex.DROP_BARE - {"linebreak"}), "sep", "textwidth", "linewidth",
    "scshape", "enspace", "tsp", "resumeSubHeadingListStart",
    "resumeSubHeadingListEnd", "resumeItemListStart", "resumeItemListEnd",
}
_LAYOUT_ARGUMENTS = {
    "section": 1, "subsection": 1, "role": 4, "proj": 3,
    "resumeSubheading": 4, "resumeSubSubheading": 2, "resumeProjectHeading": 2,
    "href": 2, "url": 1, "nolinkurl": 1,
    "vspace": 1, "hspace": 1, "rule": 2, "color": 1, "textcolor": 1,
    "setlength": 2,
    "input": 1, "include": 1, "includegraphics": 1,
    "begin": 1, "end": 1, "item": 0, "linebreak": 0, "\\": 0,
}
_ENVIRONMENT_ARGUMENTS = {
    "center": 0, "flushleft": 0, "flushright": 0, "itemize": 0, "enumerate": 0,
    "description": 0, "samepage": 0, "tabular": 1, "tabularx": 2,
    "tabular*": 2, "minipage": 1,
}


def _document_parts(tex: str) -> tuple[str, str, str]:
    start = None
    for token in latex.DOCUMENT_TOKEN.finditer(tex):
        if start is None and token.group() == r"\begin{document}":
            start = token
        elif start is not None and token.group() == r"\end{document}":
            return tex[:start.start()], tex[start.end():token.start()], tex[token.end():]
    raise ValueError(r"expected uncommented \begin{document} and \end{document}")


def _argument_span(body: str, pos: int, delimiters: str) -> tuple[str, int]:
    start = pos
    while start < len(body) and body[start] in " \t\n":
        start += 1
    end = latex._match_group(body, start, *delimiters)
    if end < 0:
        return "", pos
    return body[start:end], end


def _body_structure(body: str, wrapper_depth: int = 0) -> list[str]:
    """Collect fixed markup. Reject body commands whose argument syntax is unknown."""
    if wrapper_depth > 32:
        raise ValueError("text formatting is nested too deeply")
    markup: list[str] = []
    pos = 0
    depth = 0
    while token := _TEX_TOKEN.search(body, pos):
        pos = token.end()
        raw = token.group()
        if not raw.startswith("\\"):
            if raw == "{":
                depth += 1
            elif raw == "}":
                depth -= 1
                if depth < 0:
                    raise ValueError("unbalanced LaTeX group")
            markup.append(raw)
            continue
        if raw in _TEXT_SYMBOLS:
            continue

        name = raw[1:]
        if name in _TEXT_WRAPPERS or name in _TEXT_ARGUMENT_COMMANDS:
            arg, pos = _argument_span(body, pos, "{}")
            if not arg:
                raise ValueError(rf"\{name} requires a braced text argument")
            # Text and its presentation can move with a rewritten bullet. Any
            # fixed markup keeps its wrapper and scope in the comparison.
            nested = _body_structure(arg[1:-1], wrapper_depth + 1)
            if nested or name in _TEXT_ARGUMENT_COMMANDS:
                markup.extend([raw + "{", *nested, "}"])
            continue
        if name in _LAYOUT_BARE:
            markup.append(raw)
            continue
        if name not in _LAYOUT_ARGUMENTS:
            raise ValueError(rf"unsupported body command \{name}")

        arguments = []
        if body[pos:pos + 1] == "*":
            arguments.append("*")
            pos += 1
        optional, pos = _argument_span(body, pos, "[]")
        if optional:
            arguments.append(optional)
        count = _LAYOUT_ARGUMENTS[name]
        for _ in range(count):
            arg, pos = _argument_span(body, pos, "{}")
            if not arg:
                raise ValueError(rf"\{name} requires a braced argument")
            arguments.append(arg)
        if name == "begin":
            environment = arguments[-1][1:-1]
            if environment not in _ENVIRONMENT_ARGUMENTS:
                raise ValueError(f"unsupported body environment {environment}")
            optional, pos = _argument_span(body, pos, "[]")
            if optional:
                arguments.append(optional)
            for _ in range(_ENVIRONMENT_ARGUMENTS[environment]):
                arg, pos = _argument_span(body, pos, "{}")
                if not arg:
                    raise ValueError(f"missing arguments for {environment}")
                arguments.append(arg)
        markup.append(raw + "".join(arguments))
    if depth:
        raise ValueError("unbalanced LaTeX group")
    return markup


def check_latex_structure(master_tex: str, tailored_tex: str) -> GuardResult:
    """Permit text edits while preserving the master's executable LaTeX."""
    problems: list[str] = []
    if re.search(r"\^\^|[\x00-\x08\x0b-\x1f\x7f]", tailored_tex):
        problems.append("source contains a TeX character escape or control character")
    try:
        master_pre, master_body, master_post = _document_parts(master_tex)
        tailored_pre, tailored_body, tailored_post = _document_parts(tailored_tex)
        if master_pre.lstrip(" \t\n") != tailored_pre.lstrip(" \t\n"):
            problems.append("preamble differs from the master")
        if master_post.strip(" \t\n") != tailored_post.strip(" \t\n"):
            problems.append(r"source after \end{document} differs from the master")
        if master_body != tailored_body:
            master_markup = _body_structure(master_body)
            tailored_markup = _body_structure(tailored_body)
            if master_markup != tailored_markup:
                problems.append("body commands, their fixed arguments, or group scope "
                                "differ from the master")
    except ValueError as exc:
        problems.append(str(exc))

    problems += latex.unbalanced_environments(tailored_tex)
    master_envs = {name for action, name in latex.environments(master_tex)
                   if action == "begin"}
    tailored_envs = {name for action, name in latex.environments(tailored_tex)
                     if action == "begin"}
    for missing in sorted(master_envs - tailored_envs):
        problems.append(rf"environment \begin{{{missing}}} was removed")
    for missing in sorted(set(latex.split_sections(master_tex))
                          - set(latex.split_sections(tailored_tex))):
        problems.append(f"section {missing!r} was removed")

    return GuardResult("structure", not problems, True, problems)


# ── Length ───────────────────────────────────────────────────────────────────
def check_length_budget(
    master_tex: str,
    tailored_tex: str,
    per_section_tolerance: float = 0.12,
    total_tolerance: float = 0.05,
) -> GuardResult:
    """Warn when the tailored output grew enough to risk a second page."""
    master = latex.section_budgets(master_tex)
    tailored = latex.section_budgets(tailored_tex)

    problems: list[str] = []
    notes: list[str] = []

    for name, budget in master.items():
        got = tailored.get(name)
        if got is None or budget == 0:
            continue
        growth = (got - budget) / budget
        if growth > per_section_tolerance:
            problems.append(f"section {name!r} grew {growth:+.0%} "
                            f"({budget} -> {got} chars)")
        elif growth < -0.25:
            notes.append(f"section {name!r} shrank {growth:+.0%} "
                         f"({budget} -> {got} chars)")

    mt, tt = sum(master.values()), sum(tailored.values())
    if mt and (tt - mt) / mt > total_tolerance:
        problems.append(f"total content grew {(tt - mt) / mt:+.0%} "
                        f"({mt} -> {tt} chars)")

    # Non-blocking: a slight overrun may still fit on one page, and the
    # page-count guard settles it after the compile.
    return GuardResult("length", not problems, False, problems, notes)


# ── ATS text fidelity ────────────────────────────────────────────────────────
# Typographic ligatures: ff fi fl ffi ffl ft st
LIGATURES = {
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl",
    "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "ft", "ﬆ": "st",
}


def ligature_problems(text: str) -> tuple[list[str], list[str]]:
    """(ligature glyphs found, words containing them). Pure, so it is testable
    without needing a PDF that embeds U+FB01 — a minimal Type1 PDF cannot."""
    found = sorted({glyph for glyph in LIGATURES if glyph in text})
    if not found:
        return [], []
    affected = sorted({word.strip(".,;:()") for word in text.split()
                       if any(glyph in word for glyph in found)})
    return found, affected


def check_ats_text_fidelity(pdf_path: str) -> GuardResult:
    """Flag ligature glyphs in the compiled PDF's extractable text.

    Measured, not theoretical: tectonic (XeTeX) emits U+FB01/U+FB02 for fi/fl,
    so extraction yields "Certiﬁed", "workﬂows" and "classiﬁes". pdflatex output
    for this same resume — including every PDF previously submitted via
    Overleaf — contains none. An ATS doing exact keyword matching on extracted
    text would miss "certified" and "workflows" entirely.

    Non-blocking: it is a property of the engine, not of the tailoring, and the
    PDF is still perfectly readable by a human.

    microtype's \\DisableLigatures cannot fix this under tectonic — it errors
    with "Disabling ligatures of a font is only possible" because it needs
    pdfTeX. Under pdflatex the better fix is \\input{glyphtounicode} plus
    \\pdfgentounicode=1, which keeps the ligatures visually but corrects the
    ToUnicode map so extraction returns real letters.
    """
    try:
        from pypdf import PdfReader
    except ImportError:
        return GuardResult("ats_text", True, False, [],
                           ["pypdf not installed — text fidelity not checked"])
    try:
        text = "\n".join((page.extract_text() or "")
                         for page in PdfReader(pdf_path).pages)
    except Exception as exc:  # noqa: BLE001
        return GuardResult("ats_text", False, False,
                           [f"could not read {pdf_path}: {exc}"])

    found, affected = ligature_problems(text)
    if not found:
        return GuardResult("ats_text", True, False, [],
                           ["no ligature glyphs; extracted text is clean"])

    plain = ", ".join(f"{glyph} ({LIGATURES[glyph]})" for glyph in found)
    problems = [
        f"extracted text contains ligature glyphs {plain}; an ATS matching on "
        f"exact text would miss these words: {', '.join(affected[:8])}"
        + (" ..." if len(affected) > 8 else "")
    ]
    notes = ["compile with pdflatex instead of tectonic to avoid this — "
             "pdflatex output for this resume has no ligature glyphs"]
    return GuardResult("ats_text", False, False, problems, notes)


# ── Page count ───────────────────────────────────────────────────────────────
def check_page_count(pdf_path: str, expected: int) -> GuardResult:
    """The master is deliberately single-page; a second page is a real failure."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return GuardResult("page_count", True, False, [],
                           ["pypdf not installed — page count not checked"])
    try:
        got = len(PdfReader(pdf_path).pages)
    except Exception as exc:  # noqa: BLE001
        return GuardResult("page_count", False, False,
                           [f"could not read {pdf_path}: {exc}"])
    if got != expected:
        return GuardResult("page_count", False, False,
                           [f"tailored PDF has {got} page(s), master has "
                            f"{expected}"])
    return GuardResult("page_count", True, False, [],
                       [f"{got} page(s), matches master"])


# ── ATS parse ────────────────────────────────────────────────────────────────
# The literal round-trip is the PRIMARY check here, not the ligature scan.
#
# Check PDF text extraction using terms drawn from the candidate's own résumé.
# These common terms are potential canaries. Include only terms already visible
# in the compiled document's LaTeX body.
ATS_LITERALS = (
    "Java", "Python", "React", "JavaScript", "GitHub", "MongoDB",
    "PostgreSQL", "Certified", "Workflow", "SQLite", "REST APIs",
)


def ats_literals(tex: str) -> tuple[str, ...]:
    content = _fold(latex.tex_to_text(tex))
    return tuple(term for term in ATS_LITERALS if re.search(
        rf"(?<!\w){re.escape(_fold(term))}(?!\w)", content
    ))


# Greenhouse will not parse above 2.5 MB and SmartRecruiters caps uploads at
# 2 MB, so 2 MB is the binding limit.
MAX_PDF_BYTES = 2 * 1024 * 1024

# A one-page resume that extracts to less than this has an image-only or
# otherwise broken text layer, whatever the page count says.
MIN_CHARS_PER_PAGE = 250

_LIGATURE_RANGE = re.compile(r"[ﬀ-ﬆ]")

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

# Deliberately narrow. A loose "run of digits and separators" matches
# "2024 2025 2026" in an education section, which would let a resume with no
# phone number at all pass. So: an explicit country code, a bare ten-digit
# Indian mobile, or the grouped US shape — nothing else.
_PHONE_RE = re.compile(
    r"\+\d{1,3}[\s.\-()]*\d(?:[\s.\-()]*\d){6,}"
    r"|(?<!\d)\d{10}(?!\d)"
    r"|(?<!\d)\d{3}[.\-\s]\d{3}[.\-\s]\d{4}(?!\d)"
)

# /Keywords is comma-separated in practice but semicolons appear in the wild.
_KEYWORD_SPLIT = re.compile(r"[,;]")


def _fold(text: str) -> str:
    """NFKC + casefold, so comparison is insensitive to case and to compatibility
    forms. NFKC deliberately maps U+FB01 to "fi", which keeps ligature damage
    reported once — by the ligature check — instead of twice."""
    import unicodedata

    return unicodedata.normalize("NFKC", text).casefold()


def check_ats_parse(
    pdf_path: str,
    expected_literals: list[str] | tuple[str, ...] | None = None,
) -> GuardResult:
    """Whether the compiled PDF actually parses the way an ATS will read it.

    Six checks, in order:

      1. a text layer exists — chars/page >= 250
      2. no ligature glyphs U+FB00-U+FB06
      3. every expected literal round-trips through extraction  <- PRIMARY
      4. email and phone are in the extracted text, not only in an annotation
      5. the file is under 2 MB
      6. WARN on /Keywords terms that appear nowhere in the body

    Non-blocking, like `length`, `page_count` and `ats_text`: it describes the
    artifact rather than the tailoring, and a human should decide.
    """
    literals = list(expected_literals if expected_literals is not None
                    else ())
    problems: list[str] = []
    notes: list[str] = []

    try:
        from pypdf import PdfReader
    except ImportError:
        return GuardResult("ats_parse", True, False, [],
                           ["pypdf not installed — ATS parse not checked"])

    import os

    try:
        size = os.path.getsize(pdf_path)
    except OSError as exc:
        return GuardResult("ats_parse", False, False,
                           [f"could not stat {pdf_path}: {exc}"])

    try:
        reader = PdfReader(pdf_path)
        pages = max(1, len(reader.pages))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        meta = reader.metadata or {}
    except Exception as exc:  # noqa: BLE001
        return GuardResult("ats_parse", False, False,
                           [f"could not read {pdf_path}: {exc}"])

    folded = _fold(text)

    # 1. Text layer.
    per_page = len(text) / pages
    if per_page < MIN_CHARS_PER_PAGE:
        problems.append(
            f"text layer is too thin: {len(text)} chars over {pages} page(s) "
            f"= {per_page:.0f}/page, below the {MIN_CHARS_PER_PAGE} minimum — "
            f"an ATS would read this as an image-only PDF"
        )

    # 2. Ligature glyphs.
    found, affected = ligature_problems(text)
    if not found:
        # Belt and braces: LIGATURES covers the seven real typographic
        # ligatures, the range covers all of U+FB00-U+FB06.
        found = sorted(set(_LIGATURE_RANGE.findall(text)))
    if found:
        plain = ", ".join(f"{glyph} ({LIGATURES.get(glyph, 'ligature')})"
                          for glyph in found)
        problems.append(
            f"extracted text contains ligature glyphs {plain}; exact-match "
            f"keyword parsing would miss: {', '.join(affected[:8]) or 'n/a'}"
            + (" ..." if len(affected) > 8 else "")
        )

    # 3. Known literals — the primary check.
    missing = [literal for literal in literals
               if _fold(literal) not in folded]
    if missing:
        problems.append(
            f"{len(missing)} of {len(literals)} expected literals did not "
            f"survive text extraction: {', '.join(missing)} — the text layer "
            f"is dropping or substituting characters"
        )

    # 4. Contact details in the text layer.
    if not _EMAIL_RE.search(text):
        problems.append("no email address in the extracted text — a link "
                        "annotation alone is not read by most parsers")
    if not _PHONE_RE.search(text):
        problems.append("no phone number in the extracted text")

    # 5. Size.
    if size >= MAX_PDF_BYTES:
        problems.append(
            f"file is {size / 1024 / 1024:.1f} MB; SmartRecruiters caps "
            f"uploads at 2 MB and Greenhouse stops parsing above 2.5 MB"
        )

    # 6. Orphan /Keywords — a WARN, never a failure.
    raw_keywords = str(meta.get("/Keywords") or "")
    keywords = [term.strip() for term in _KEYWORD_SPLIT.split(raw_keywords)
                if term.strip()]
    orphans = [term for term in keywords if _fold(term) not in folded]
    if orphans:
        notes.append(
            f"{len(orphans)} of {len(keywords)} /Keywords terms appear nowhere "
            f"in the body text: {', '.join(orphans[:12])}"
            + (" ..." if len(orphans) > 12 else "")
            + " — PDF metadata keywords are inert for ATS parsing (Tika routes "
              "DocInfo/XMP and body text through disjoint channels), so these "
              "buy nothing and read as stuffing on the parsed-text pane"
        )
    elif keywords:
        notes.append(f"all {len(keywords)} /Keywords terms also appear in the "
                     f"body text")

    if not problems:
        notes.append(f"{len(literals)} literals round-tripped; {len(text)} "
                     f"chars over {pages} page(s); {size / 1024:.0f} KB")

    return GuardResult("ats_parse", not problems, False, problems, notes)
