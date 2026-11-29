import "../src/styles.css";
import "./workspace.css";
import { setupMap } from "../src/bbox-map";
import { parseBounds, parseDates } from "../src/constraints";
import type { BBox } from "../src/types";
import kauniainenDataUrl from "./cases/kauniainen/canopy-assessment.json?url&no-inline";
import kauniainenReportUrl from "./cases/kauniainen/canopy-assessment.md?url&no-inline";
import kauniainenBriefUrl from "./cases/kauniainen/evidence-brief.json?url&no-inline";
import kauniainenQgisUrl from "./cases/kauniainen/qgis-verification.json?url&no-inline";
import cascaisBoundaryUrl from "./cases/cascais/municipal-boundary.geojson?url&no-inline";

interface KauniainenCase {
  observation_year: number;
  land_cover_edition: number;
  boundary_year: number;
  mapped_tree_canopy_area_m2: number;
  mapped_canopy_percent_of_classified_area: number;
  classified_coverage_percent: number;
  unclassified_area_m2: number;
  method: string;
  limitations: string;
  provision: string;
  provision_url: string;
  qgis_verification: {
    agrees: boolean;
    qgis: string;
    differences_m2: Record<string, number>;
    tolerance_m2: number;
  };
  provenance: {
    hsy_catalogue: string;
    hsy_method: string;
    boundary_catalogue: string;
    hsy_attribution: string;
    licence: string;
  };
}

interface Version {
  snapshot_id: string;
  model_version: string;
  build_id: string;
  ranker: string;
}
interface Evidence {
  requirement: {
    id: string;
    observable: string | null;
    verbatim_evidence: string;
    parent_evidence: string | null;
    referenced_sections: string[];
    search_profile: { query: string | null } | null;
  };
  section: { article: string; paragraph: string | null; point: string | null; provenance: { source_url: string } };
}
interface Candidate {
  id: string;
  source: string;
  title: string;
  evidence: string;
  source_url: string;
  evidence_use: { note: string; source_url: string } | null;
}
type Rating = "meets" | "partial" | "fails" | "unknown";
interface Boundary {
  label: string;
  source_url: string;
  geometry: Record<string, unknown>;
}
interface AssessmentInputs {
  title: string;
  requirement_id: string;
  bbox?: BBox | null;
  start?: string | null;
  end?: string | null;
  max_resolution_m?: number | null;
  boundary?: Boundary;
  allow_context: boolean;
  strict_metadata: boolean;
  top_k: number;
}
interface Assessment {
  id: string;
  version: Version;
  evidence: Evidence;
  inputs: AssessmentInputs;
  collections: {
    candidate: Candidate;
    overall: Rating;
    coverage_level?: "item_footprint";
    criteria: { name: string; status: Rating; detail: string; source_url: string }[];
  }[];
  projects: Candidate[];
  limitation: string;
  saved_at?: string;
  brief?: Brief;
  reviewed_projects?: ReviewedProject[];
  copernicus_coverage?: Record<string, CopernicusCoverage>;
  canopy_baseline?: CanopyBaseline;
  hsy_canopy?: HsyMeasurement;
}
interface CopernicusCoverage {
  detail: string;
  limitation: string;
  checked_at: string;
  status: "overlap_found" | "no_overlap_found" | "inconclusive";
  limited: boolean;
  verified_footprint?: { item_id: string; boundary_sha256: string } | null;
  items: { id: string; start: string; end: string; source_url: string }[];
}
interface CanopyBaseline {
  year: number;
  coverage_percent: number;
  canopy_area_m2: number | null;
  canopy_percent_valid_area: number | null;
  valid_cells: number;
  selected_cells: number;
  method: string;
  limitations: string;
}
interface HsyMeasurement {
  archive: string;
  observation_year: number;
  land_cover_edition: number;
  mapped_tree_canopy_area_m2: number;
  mapped_canopy_percent_of_classified_area: number;
  classified_coverage_percent: number;
  unclassified_area_m2: number;
  method: string;
  limitations: string;
  provenance: { hsy_method: string; hsy_catalogue: string; boundary_catalogue: string };
  qgis_verification?: HsyVerification;
}
interface HsyVerification {
  qgis: string;
  agrees: boolean;
  differences_m2: Record<string, number>;
  tolerance_m2: number;
}
interface ReviewedProject {
  id: string;
  title: string;
  source_url: string;
  excerpts: { field: string; text: string }[];
  note: string;
}
interface Brief {
  status: "draft" | "insufficient_evidence";
  needs_refresh?: boolean;
  model: { name: string } | null;
  claims: { kind: "requirement" | "contribution" | "coverage" | "verification" | "gap"; title: string; text: string; url: string | null }[];
}
interface Summary { id: string; title: string; saved_at: string }
interface SearchCriterion {
  name: string;
  requested: string;
  status: "meets" | "misses" | "unknown";
  documented: string | null;
  field: string | null;
  excerpt: string | null;
}
interface HybridResult {
  id: string;
  title: string;
  source_url: string;
  role: "direct" | "supporting";
  scope_note: string;
  evidence: { field: string; text: string };
  criteria: SearchCriterion[];
  evidence_sha256?: string;
}
interface HybridResponse {
  status: "matches" | "no_good_match";
  message: string | null;
  interpreted_area?: string;
  interpreted_query?: string;
  query_language?: "es" | "fr" | "de";
  interpreted_cadence?: string;
  results: HybridResult[];
  alternatives: HybridResult[];
  snapshot_id: string;
  index_id: string;
}
interface ProjectSearch {
  query: string;
  snapshotId: string;
  indexId: string;
}

const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const form = element<HTMLFormElement>("assessment-form");
const fields = element<HTMLFieldSetElement>("assessment-fields");
const provision = element<HTMLSelectElement>("provision");
const contribution = element<HTMLSelectElement>("contribution");
const save = element<HTMLButtonElement>("save");
const draft = element<HTMLButtonElement>("draft-brief");
const briefStatus = element("brief-status");
const coordinates = ["west", "south", "east", "north"];
const input = (name: string) => form.elements.namedItem(name) as HTMLInputElement;
const legal = element("legal");
const results = element("results");
const heading = element("results-heading");
const exports = element("exports");
const formStatus = element("form-status");
const resultStatus = element("result-status");
const savedStatus = element("saved-status");
const savedList = element("saved-list");
const mapPanel = element<HTMLDetailsElement>("map-panel");
const boundaryFile = element<HTMLInputElement>("boundary-file");
const boundaryStatus = element("boundary-status");
const canopyCollection = "cdse:clms_vlcc_tree-cover-density_europe_10m_yearly_v1";
const evidence = new Map<string, Evidence>();
let current: Assessment | undefined;
let busy = false;
let available = false;
let map: Awaited<ReturnType<typeof setupMap>> | undefined;
let boundary: Boundary | undefined;

const labels: Record<Rating, string> = {
  meets: "Meets", partial: "Partial", fails: "Fails", unknown: "Unknown",
};

const catalogueNames: Record<string, string> = {
  cdse: "Copernicus Data Space",
  clms: "Copernicus Land Monitoring",
  cmr: "NASA Earthdata",
};

type Step = "requirement" | "evidence" | "coverage" | "export";
const flow = element("assessment-flow");
const panels = flow.querySelectorAll<HTMLElement>("[data-step]");
const stepButtons = flow.querySelectorAll<HTMLButtonElement>(".flow-nav [data-go]");
const liveContent = flow.querySelectorAll<HTMLElement>('[data-assessment-mode="live"]');
const exampleContent = flow.querySelectorAll<HTMLElement>('[data-assessment-mode="example"]');
const caseContent = flow.querySelectorAll<HTMLElement>("[data-case-content]");
const openExample = element<HTMLButtonElement>("example-kauniainen");
const examplePreview = new URLSearchParams(location.search).get("example") === "kauniainen";
let activeStep: Step = "requirement";
let liveStep: Step = activeStep;
let showingExample = false;
let exampleLoaded = false;
let exampleLoading = false;

function showStep(step: Step) {
  activeStep = step;
  for (const panel of panels) panel.hidden = panel.dataset.step !== step;
  for (const button of stepButtons) {
    if (button.dataset.go === step) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  }
  flow.querySelector<HTMLElement>(`[data-step="${step}"] .step-heading`)?.focus({ preventScroll: true });
  flow.scrollIntoView({ block: "start" });
}

function renderAssessmentHeader() {
  heading.textContent = showingExample ? "Tree canopy in Kauniainen" : input("title").value.trim() || "New assessment";
  save.hidden = showingExample || !current || Boolean(current.saved_at);
  resultStatus.textContent = current
    ? (current.saved_at ? "Saved assessment" : "Assessment preview") + " · " + legalLabel(current.evidence)
    : "";
}

function showMode(exampleMode: boolean) {
  showingExample = exampleMode;
  for (const content of liveContent) content.hidden = exampleMode;
  for (const content of exampleContent) content.hidden = !exampleMode;
  if (examplePreview) element("return-assessment").hidden = true;
  for (const content of caseContent) content.hidden = !exampleMode || !exampleLoaded;
  element("kauniainen-feedback").hidden = !exampleMode || exampleLoaded;
  renderAssessmentHeader();
}

function node<K extends keyof HTMLElementTagNameMap>(tag: K, text?: string) {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  return item;
}

function source(url: string, label = "Read source") {
  const parsed = URL.canParse(url) ? new URL(url) : undefined;
  if (parsed?.protocol !== "https:" || parsed.username || parsed.password) return node("span");
  const link = node("a", label);
  link.href = parsed.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

async function request<T>(url: string, body?: unknown, signal?: AbortSignal, method = body === undefined ? "GET" : "POST"): Promise<T> {
  const response = await fetch(url, {
    method, signal, cache: "no-store",
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    const validation = Array.isArray(payload.detail) ? payload.detail[0]?.msg : undefined;
    throw new Error(validation || (typeof payload.detail === "string" ? payload.detail : "The local service could not complete this request."));
  }
  return response.json() as Promise<T>;
}

function coverageLabel(coverage: number) {
  if (coverage > 99.99 && coverage < 100) return ">99.99%";
  if (coverage > 0 && coverage < 0.01) return "<0.01%";
  return coverage.toLocaleString("en", { maximumFractionDigits: 2 }) + "%";
}

function differenceLabel(difference: number) {
  return difference > 0 && difference < 0.001 ? "under 0.001 m²" : difference.toFixed(3) + " m²";
}

function renderKauniainen(result: KauniainenCase) {
  const area = new Intl.NumberFormat("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const { qgis_verification: qgis, provenance } = result;
  const largestDifference = Math.max(...Object.values(qgis.differences_m2).map(Math.abs));
  element("kauniainen-requirement").replaceChildren(
    source(result.provision_url, result.provision + " on EUR-Lex"),
    node("span", " covers the monitoring of urban green space and urban tree canopy. This pilot measures the canopy component."),
  );
  element("kauniainen-boundary").textContent = `Kauniainen, Finland · ${result.boundary_year} municipal boundary`;
  element("kauniainen-year").textContent = String(result.observation_year);
  element("kauniainen-edition").textContent =
    `HSY land-cover edition ${result.land_cover_edition}, derived from ${result.observation_year} aerial observations. The National Land Survey boundary defines the study area.`;
  element("kauniainen-area").textContent = `${area.format(result.mapped_tree_canopy_area_m2 / 10_000)} ha`;
  element("kauniainen-share").textContent = `${result.mapped_canopy_percent_of_classified_area.toFixed(2)}%`;
  element("kauniainen-case-status").textContent = `Completed pilot · ${result.observation_year} observations`;
  element("kauniainen-coverage").textContent = coverageLabel(result.classified_coverage_percent);
  element("kauniainen-unclassified").textContent = `${area.format(result.unclassified_area_m2)} m² outside the classified area.`;
  const agreement = element("kauniainen-agreement");
  agreement.classList.add(qgis.agrees ? "meets" : "fails");
  agreement.textContent = qgis.agrees ? "Agrees within tolerance" : "Outside tolerance";
  element("kauniainen-qgis").textContent =
    `QGIS ${qgis.qgis} recalculated all three areas. The largest difference was ${differenceLabel(largestDifference)} against a ${qgis.tolerance_m2} m² tolerance.`;
  element("kauniainen-audit-values").textContent =
    `Recorded coverage ${result.classified_coverage_percent.toFixed(6)}%. Largest QGIS difference ${largestDifference.toPrecision(3)} m².`;
  element("kauniainen-method").textContent = result.method;
  element("kauniainen-limitations").textContent = result.limitations;
  const sources = element("kauniainen-sources");
  sources.replaceChildren();
  for (const link of [
    source(provenance.hsy_catalogue, "HSY land-cover dataset"),
    source(provenance.hsy_method, "HSY mapping method"),
    source(provenance.boundary_catalogue, "National Land Survey of Finland boundaries"),
    source(provenance.licence, "CC BY 4.0 licence"),
  ]) {
    const item = node("li");
    item.append(link);
    sources.append(item);
  }
  element("kauniainen-attribution").textContent = provenance.hsy_attribution;
  element<HTMLAnchorElement>("kauniainen-report").href = kauniainenReportUrl;
  element<HTMLAnchorElement>("kauniainen-json").href = kauniainenDataUrl;
}

function kauniainenCitation(url: string) {
  if (url !== "canopy-assessment.json" && url !== "qgis-verification.json") return source(url);
  const receipt = url === "qgis-verification.json";
  const link = node("a", receipt ? "Download QGIS receipt (JSON)" : "Download measurement evidence (JSON)");
  link.href = receipt ? kauniainenQgisUrl : kauniainenDataUrl;
  link.download = url;
  return link;
}

async function loadExample() {
  if (exampleLoaded || exampleLoading) return;
  const status = element("kauniainen-status");
  const retry = element("kauniainen-retry");
  status.textContent = "Loading the completed assessment…";
  retry.hidden = true;
  exampleLoading = true;
  try {
    const [measurement, brief] = await Promise.all([
      request<KauniainenCase>(kauniainenDataUrl), request<Brief>(kauniainenBriefUrl),
    ]);
    renderKauniainen(measurement);
    element("kauniainen-brief-status").textContent = brief.model ? "Drafted locally with " + brief.model.name + "." : "";
    renderBriefClaims(element("kauniainen-brief-claims"), brief, kauniainenCitation);
    exampleLoaded = true;
    if (showingExample) showMode(true);
  } catch {
    status.textContent = "The completed assessment could not load.";
    retry.hidden = false;
  } finally {
    exampleLoading = false;
  }
}

function legalLabel(row: Evidence) {
  const { article, paragraph, point } = row.section;
  return "Article " + article + (paragraph ? "(" + paragraph + ")" : "") + (point ? "(" + point + ")" : "");
}

function updateLegal(row?: Evidence) {
  legal.hidden = !row;
  legal.replaceChildren();
  if (!row) return;
  legal.append(source(row.section.provenance.source_url, "Read " + legalLabel(row) + " on EUR-Lex"));
  if (row.requirement.parent_evidence) legal.append(node("blockquote", row.requirement.parent_evidence));
  legal.append(node("blockquote", row.requirement.verbatim_evidence));
  if (row.requirement.referenced_sections.length) {
    legal.append(node("p", "References · " + row.requirement.referenced_sections.join(", ")));
  }
}

function updateMap() {
  try {
    map?.setArea(parseBounds(coordinates.map(name => input(name).value)));
  } catch {
    map?.setArea(undefined);
  }
}

function setBounds(area?: BBox | null) {
  coordinates.forEach((name, index) => { input(name).value = area ? String(area[index]) : ""; });
  updateMap();
}

function clearResults() {
  current = undefined;
  results.hidden = true;
  element("evidence-empty").hidden = false;
  element("reviewed-projects").hidden = true;
  exports.hidden = true;
  element("evidence-brief").hidden = true;
  element("export-status").textContent = "Find evidence to prepare an assessment for export.";
  renderCoverage();
  renderAssessmentHeader();
  formStatus.textContent = "";
  history.replaceState(null, "", window.location.pathname);
  syncPinActions();
}

function setBusy(value: boolean) {
  busy = value;
  fields.disabled = value || !available;
  for (const preset of assessmentExamples) preset.button.disabled = fields.disabled;
  save.disabled = value;
  openExample.disabled = value;
}

function renderBrief(brief?: Brief) {
  draft.hidden = Boolean(brief && !brief.needs_refresh);
  draft.textContent = brief?.needs_refresh ? "Refresh evidence brief" : "Draft evidence brief";
  draft.disabled = false;
  briefStatus.textContent = brief?.needs_refresh
    ? "This draft reflects earlier assessment evidence. Refresh it to use the current evidence."
    : brief?.model ? "Drafted locally with " + brief.model.name + "."
      : brief ? "No qualifying product evidence for the selected criteria." : "";
  renderBriefClaims(element("brief-claims"), brief, url => {
    if (!/^\/workspace-api\/assessments\/[0-9a-f]{24}\/export\/json$/.test(url)) return source(url);
    const link = node("a", "Download assessment evidence (JSON)");
    link.href = url;
    return link;
  });
}

function renderBriefClaims(claims: HTMLElement, brief?: Brief, citation: (url: string) => HTMLElement = source) {
  claims.replaceChildren();
  if (!brief) return;
  for (const [kind, label] of [["requirement", "Monitoring requirement"],
    ["contribution", "Product evidence"], ["coverage", "Verified coverage"], ["verification", "Independent verification"],
    ["gap", "Evidence gaps"]] as const) {
    const section = brief.claims.filter(claim => claim.kind === kind);
    if (!section.length) continue;
    const list = node("ul");
    for (const claim of section) {
      const row = node("li");
      row.append(node("strong", claim.title), node("p", claim.text));
      if (claim.url) row.append(citation(claim.url));
      list.append(row);
    }
    claims.append(node("h4", label), list);
  }
}

function applySavedBrief(data: Assessment, saved: Assessment) {
  if (current === data && data.brief && !draft.disabled) {
    data.brief = saved.brief;
    renderBrief(data.brief);
  }
}

function canopyPanel(data: Assessment) {
  const panel = node("div");
  panel.className = "copernicus-coverage";
  const button = node("button", data.canopy_baseline ? "Recalculate canopy baseline" : "Calculate canopy baseline");
  button.type = "button";
  const status = node("p");
  status.setAttribute("role", "status");
  const numbers = node("div");
  panel.append(node("h4", "Canopy baseline"), button, status, numbers);
  const start = data.inputs.start?.slice(0, 10);
  const end = data.inputs.end?.slice(0, 10);
  const fullYear = start?.endsWith("-01-01") && end === start.slice(0, 4) + "-12-31";

  function show(result: CanopyBaseline) {
    const canopy = result.canopy_area_m2 === null ? "No valid cells for a canopy estimate."
      : (result.canopy_area_m2 / 10_000).toLocaleString(undefined, { maximumFractionDigits: 2 })
        + " ha canopy · " + result.canopy_percent_valid_area?.toFixed(2) + "% of valid area";
    const coverage = result.coverage_percent.toFixed(2) + "% valid-pixel coverage · " +
      result.valid_cells.toLocaleString() + " of " + result.selected_cells.toLocaleString() + " cells";
    numbers.replaceChildren(node("p", result.year + " · " + canopy), node("p", coverage),
      node("p", result.method), node("p", result.limitations));
  }

  function sync(report?: CopernicusCoverage) {
    button.disabled = !fullYear || report?.status !== "overlap_found" || report.limited;
    status.textContent = !fullYear ? "Select one full calendar year."
      : button.disabled ? "Check Copernicus items before calculating."
        : data.canopy_baseline ? "" : "Uses the native GeoTIFF tiles in the workspace raster directory.";
    if (data.canopy_baseline) show(data.canopy_baseline);
  }

  button.addEventListener("click", async () => {
    button.disabled = true;
    status.textContent = "Reading native canopy pixels…";
    try {
      const url = "/workspace-api/assessments/" + data.id + "/canopy-baseline";
      data.canopy_baseline = await request<CanopyBaseline>(url, undefined, undefined, "PUT");
      button.textContent = "Recalculate canopy baseline";
      show(data.canopy_baseline);
      status.textContent = "Canopy baseline saved to the assessment.";
      if (current === data && data.brief) {
        try {
          applySavedBrief(data, await request<Assessment>("/workspace-api/assessments/" + data.id));
        } catch {
          status.textContent += " Reopen the assessment to refresh its brief status.";
        }
      }
    } catch (error) {
      status.textContent = (error as Error).message;
    } finally {
      button.disabled = false;
    }
  });
  return { panel, sync };
}

function copernicusCoveragePanel(data: Assessment, candidate: Candidate) {
  const section = node("section");
  section.className = "copernicus-coverage";
  const button = node("button");
  button.type = "button";
  const status = node("p");
  status.setAttribute("role", "status");
  const evidence = node("div");
  section.append(node("h4", "Copernicus item coverage"), button, status, evidence);
  const canopy = data.inputs.boundary && candidate.id === canopyCollection ? canopyPanel(data) : undefined;
  if (canopy) section.append(canopy.panel);

  function show(report?: CopernicusCoverage) {
    canopy?.sync(report);
    button.textContent = report ? "Refresh Copernicus items" : "Check Copernicus items";
    status.textContent = report?.detail ?? "Query Copernicus using this assessment’s saved bounds and dates.";
    evidence.replaceChildren();
    if (!report) return;
    if (report.items.length) {
      const list = node("ul");
      for (const item of report.items) {
        const row = node("li");
        const start = item.start.slice(0, 10);
        const end = item.end.slice(0, 10);
        row.append(source(item.source_url, item.id), node("small", start === end ? start : start + " to " + end));
        list.append(row);
      }
      evidence.append(list);
    }
    const checked = node("small", "Checked " + new Date(report.checked_at).toLocaleString());
    evidence.append(node("p", report.limitation), checked);
  }

  show(data.copernicus_coverage?.[candidate.id]);
  button.addEventListener("click", async () => {
    button.disabled = true;
    status.textContent = "Checking Copernicus items…";
    try {
      const url = "/workspace-api/assessments/" + data.id + "/copernicus-coverage/" + encodeURIComponent(candidate.id);
      const report = await request<CopernicusCoverage>(url, undefined, undefined, "PUT");
      data.copernicus_coverage ??= {};
      const wasVerified = data.copernicus_coverage[candidate.id]?.verified_footprint;
      data.copernicus_coverage[candidate.id] = report;
      show(report);
      if (report.verified_footprint || wasVerified) {
        try {
          const saved = await request<Assessment>("/workspace-api/assessments/" + data.id);
          const updated = saved.collections.find(item => item.candidate.id === candidate.id);
          if (current === data && updated) {
            data.collections = data.collections.map(item => item.candidate.id === candidate.id ? updated : item);
            renderCollectionEvidence(data);
            applySavedBrief(data, saved);
          }
        } catch {
          status.textContent = report.detail + " Reopen the saved assessment to refresh its Evidence ratings.";
        }
      }
    } catch (error) {
      status.textContent = (error as Error).message;
    } finally {
      button.disabled = false;
    }
  });
  return section;
}

function renderHsyCanopy(data?: Assessment) {
  const container = element("hsy-canopy");
  container.replaceChildren();
  if (!data || legalLabel(data.evidence) !== "Article 20(1)(b)") return;
  const panel = node("section");
  panel.className = "hsy-panel";
  const title = node("h4", "Measure canopy from HSY land cover");
  title.id = "hsy-canopy-heading";
  panel.setAttribute("aria-labelledby", title.id);
  panel.append(title, node("p", "HSY 2024 vector edition · 2023 observations. Choose a prepared archive that covers your uploaded study polygon."));
  container.append(panel);
  if (!data.inputs.boundary || !data.saved_at) {
    panel.append(node("p", data.inputs.boundary
      ? "Save this assessment to record the calculation and export it."
      : "Upload a GeoJSON study boundary in Requirement, then save the assessment."));
    return;
  }

  const status = node("p");
  status.className = "status";
  status.setAttribute("role", "status");
  const archive = node("select");
  archive.id = "hsy-archive";
  archive.append(new Option("Choose a local HSY archive", ""));
  const label = node("label", "HSY source archive");
  label.htmlFor = archive.id;
  label.append(archive);
  const calculate = node("button", "Calculate HSY canopy");
  calculate.type = "button";
  calculate.disabled = true;
  const toolbar = node("div");
  toolbar.className = "hsy-actions";
  toolbar.append(label, calculate);

  const findings = node("div");
  const verification = node("input");
  verification.type = "file";
  verification.id = "hsy-receipt";
  verification.accept = ".json,application/json";
  const verifyLabel = node("label", "Attach QGIS receipt (JSON)");
  verifyLabel.htmlFor = verification.id;
  verifyLabel.append(verification);
  panel.append(findings, toolbar, status, verifyLabel);
  const url = "/workspace-api/assessments/" + data.id + "/hsy-canopy";

  function show(result?: HsyMeasurement) {
    calculate.textContent = result ? "Recalculate HSY canopy" : "Calculate HSY canopy";
    verifyLabel.hidden = !result;
    findings.replaceChildren();
    if (!result) return;
    const numbers = node("dl");
    numbers.className = "canopy-case-metrics";
    for (const [name, value] of [
      ["Mapped canopy", (result.mapped_tree_canopy_area_m2 / 10_000).toFixed(2) + " ha"],
      ["Share of classified area", result.mapped_canopy_percent_of_classified_area.toFixed(2) + "%"],
      ["Classified coverage", coverageLabel(result.classified_coverage_percent)],
    ]) {
      const metric = node("div");
      metric.append(node("dt", name), node("dd", value));
      numbers.append(metric);
    }
    const method = node("details");
    method.className = "step-disclosure";
    method.append(node("summary", "Method and sources"),
      node("p", "Recorded coverage " + result.classified_coverage_percent.toFixed(6) + "%."),
      node("p", result.method), node("p", result.limitations),
      source(result.provenance.hsy_method, "HSY mapping method"));
    findings.append(numbers, node("p", result.unclassified_area_m2.toFixed(2) + " m² outside the classified area."), method);
    if (result.qgis_verification) {
      const check = result.qgis_verification;
      const largest = Math.max(...Object.values(check.differences_m2));
      const receipt = node("p", "QGIS " + check.qgis
        + (check.agrees ? " agrees within tolerance. " : " exceeds tolerance. ")
        + "Largest area difference " + differenceLabel(largest) + " against a " + check.tolerance_m2 + " m² tolerance.");
      receipt.className = "canopy-case-verification";
      findings.append(receipt);
    }
  }

  show(data.hsy_canopy);
  void request<string[]>("/workspace-api/hsy-archives").then(names => {
    archive.append(...names.map(name => new Option(name, name)));
    archive.value = data.hsy_canopy?.archive ?? "";
    calculate.disabled = !archive.value;
    if (!names.length) status.textContent = "Prepare a local archive with scripts/prepare_hsy_canopy.py before calculating.";
  }).catch(error => { status.textContent = (error as Error).message; });
  archive.addEventListener("change", () => { calculate.disabled = !archive.value; });
  calculate.addEventListener("click", async () => {
    calculate.disabled = archive.disabled = verification.disabled = true;
    status.textContent = "Clipping and combining HSY polygons. A municipal calculation can take several minutes.";
    try {
      data.hsy_canopy = await request<HsyMeasurement>(url, { archive: archive.value }, undefined, "PUT");
      show(data.hsy_canopy);
      status.textContent = "Canopy measurement saved to the assessment.";
      if (current === data && data.brief) applySavedBrief(data, await request<Assessment>("/workspace-api/assessments/" + data.id));
    } catch (error) {
      status.textContent = (error as Error).message;
    } finally {
      calculate.disabled = archive.disabled = verification.disabled = false;
    }
  });
  verification.addEventListener("change", async () => {
    const file = verification.files?.[0];
    if (!file || !data.hsy_canopy) return;
    verification.disabled = true;
    try {
      if (file.size > 65536) throw new Error("Choose a QGIS receipt under 64 KB.");
      data.hsy_canopy.qgis_verification = await request<HsyVerification>(
        url + "/qgis", JSON.parse((await file.text()).replace(/^\uFEFF/, "")), undefined, "PUT");
      show(data.hsy_canopy);
      status.textContent = "QGIS receipt saved to the assessment.";
      if (current === data && data.brief) applySavedBrief(data, await request<Assessment>("/workspace-api/assessments/" + data.id));
    } catch (error) {
      status.textContent = (error as Error).message;
    } finally {
      verification.value = "";
      verification.disabled = false;
    }
  });
}

function renderCoverage(data?: Assessment) {
  renderHsyCanopy(data);
  const status = element("coverage-status");
  const products = element("coverage-products");
  products.replaceChildren();
  if (!data) {
    status.textContent = "Find datasets in Evidence to see which products support a coverage check.";
    return;
  }
  const candidates = data.collections.map(item => item.candidate)
    .filter(candidate => candidate.source === "cdse" && /^cdse:[A-Za-z0-9_-]{1,160}$/.test(candidate.id));
  if (!candidates.length) {
    status.textContent = "The screened products have no Copernicus items to check here. Review their source records in Evidence.";
    return;
  }
  if (!data.inputs.bbox || !data.inputs.start || !data.inputs.end) {
    status.textContent = "Set an area and both dates in Requirement to check Copernicus items.";
    return;
  }
  if (!data.saved_at) {
    status.textContent = "Save this assessment to check Copernicus items and keep their coverage in the report.";
    return;
  }
  status.textContent = "Open a product to check items against your saved area and dates. For a canopy baseline, use the checked 10 m product, a study boundary and the original tiles.";
  for (const candidate of candidates) {
    const card = node("details");
    card.className = "result-detail coverage-product";
    const body = node("div");
    body.className = "record-body";
    body.append(copernicusCoveragePanel(data, candidate));
    card.append(node("summary", candidate.title), body);
    products.append(card);
  }
}

function renderResults(data: Assessment, focus = true) {
  current = data;
  if (data.inputs.boundary) setBounds(data.inputs.bbox);
  renderAssessmentHeader();
  exports.hidden = !data.saved_at;
  element("export-status").textContent = data.saved_at
    ? "Download the assessment with its recorded evidence and gaps."
    : "Save this assessment to download its report.";
  exports.replaceChildren();
  if (data.saved_at) {
    for (const [extension, label] of [["md", "Download assessment Markdown"], ["csv", "Download criteria CSV"], ["json", "Download evidence JSON"]]) {
      const link = node("a", label);
      link.href = "/workspace-api/assessments/" + data.id + "/export/" + extension;
      exports.append(link);
    }
  }
  element("evidence-brief").hidden = !data.saved_at;
  element("reviewed-projects").hidden = !data.saved_at;
  renderBrief(data.brief);
  renderReviewedProjects();
  syncPinActions();
  renderCollectionEvidence(data);
  const projects = element("projects");
  projects.replaceChildren(node("h3", "Research projects"), node("p", "Search leads for review."));
  if (!data.projects.length) projects.append(node("p", "No research projects matched this provision."));
  for (const project of data.projects) {
    const card = node("details");
    card.className = "result-detail";
    const body = node("div");
    body.className = "record-body";
    body.append(node("p", project.evidence_use?.note ?? project.evidence),
      source(project.evidence_use?.source_url ?? project.source_url, "Open project evidence"));
    card.append(node("summary", project.title), body);
    projects.append(card);
  }
  renderCoverage(data);
  results.hidden = false;
  element("evidence-empty").hidden = true;
  if (focus) showStep("evidence");
}

function renderCollectionEvidence(data: Assessment) {
  element("evidence-scope").hidden = Boolean(data.inputs.bbox || data.inputs.start || data.inputs.end);
  element("evidence-footprint").hidden = !data.collections.some(item => item.coverage_level === "item_footprint");
  const totals = { meets: 0, partial: 0, fails: 0, unknown: 0 };
  for (const item of data.collections) totals[item.overall]++;
  const overview = element("assessment-summary");
  overview.hidden = data.collections.length === 0;
  overview.replaceChildren(...(["meets", "partial", "unknown", "fails"] as const).map(rating => {
    const total = node("div");
    total.className = "rating-total " + rating;
    total.append(node("dt", labels[rating]), node("dd", String(totals[rating])));
    return total;
  }));
  const collections = element("collections");
  const limitation = node("p", data.limitation);
  limitation.className = "result-intro";
  collections.replaceChildren(node("h3", "EO products"), limitation);
  if (!data.collections.length) {
    collections.append(node("p", data.evidence.requirement.search_profile?.query === null
      ? "This provision sets timing or procedure. See the legal text in Requirement."
      : "No collections matched these criteria in the selected snapshot."));
  }
  const order: Rating[] = ["meets", "partial", "unknown", "fails"];
  for (const item of [...data.collections].sort((left, right) => order.indexOf(left.overall) - order.indexOf(right.overall))) {
    const card = node("details");
    card.className = "result-detail";
    const label = node("span", item.overall === "meets" && item.coverage_level === "item_footprint"
      ? "Meets at item level"
      : labels[item.overall]);
    label.className = "rating " + item.overall;
    const summary = node("summary");
    const identity = node("span");
    identity.className = "record-identity";
    identity.append(node("strong", item.candidate.title), node("small", catalogueNames[item.candidate.source] ?? item.candidate.source));
    summary.append(identity, label);
    const checks = node("dl");
    checks.className = "assessment-checks";
    for (const check of item.criteria) {
      const criterion = node("div");
      const title = node("dt", check.name);
      const badge = node("span", labels[check.status]);
      badge.className = "rating " + check.status;
      title.append(badge);
      const detail = node("dd");
      detail.append(node("p", check.detail), source(check.source_url));
      criterion.append(title, detail);
      checks.append(criterion);
    }
    const body = node("div");
    body.className = "record-body";
    body.append(checks, source(item.candidate.source_url, "Open catalogue record"));
    if (item.candidate.evidence) {
      const match = node("details");
      match.className = "matched-record";
      match.append(node("summary", "Why it appeared in search"), node("p", item.candidate.evidence));
      body.append(match);
    }
    card.append(summary, body);
    collections.append(card);
  }
}

async function loadSaved() {
  const recent = await request<Summary[]>("/workspace-api/assessments");
  savedStatus.textContent = recent.length ? "" : "Save an assessment to return to its evidence and exports.";
  savedList.replaceChildren(...recent.map(item => {
    const row = node("li");
    const link = node("a", item.title);
    link.href = "?assessment=" + item.id;
    const savedOn = node("time", new Date(item.saved_at).toLocaleDateString(undefined, { dateStyle: "medium" }));
    savedOn.dateTime = item.saved_at;
    row.append(link, savedOn);
    return row;
  }));
}

function restore(data: Assessment) {
  input("title").value = data.inputs.title;
  provision.value = data.inputs.requirement_id;
  setBounds(data.inputs.bbox);
  setBoundary(data.inputs.boundary);
  element<HTMLDetailsElement>("boundary-panel").open = Boolean(boundary);
  input("start").value = data.inputs.start?.slice(0, 10) ?? "";
  input("end").value = data.inputs.end?.slice(0, 10) ?? "";
  input("resolution").value = data.inputs.max_resolution_m?.toString() ?? "";
  input("strict").checked = data.inputs.strict_metadata;
  contribution.value = data.inputs.allow_context ? "context" : "direct";
  updateLegal(data.evidence);
  renderResults(data, false);
  if (showingExample) liveStep = "evidence";
  else showStep("evidence");
}

async function start() {
  await loadSaved().catch(error => { savedStatus.textContent = error.message; });
  try {
    const [version, provisions] = await Promise.all([
      request<Version>("/version"), request<Evidence[]>("/workspace-api/requirements"),
    ]);
    const groups = [node("optgroup"), node("optgroup")];
    [groups[0].label, groups[1].label] = ["Monitoring indicators", "Timing and procedure"];
    const order = new Intl.Collator("en", { numeric: true });
    provisions.sort((left, right) => order.compare(legalLabel(left), legalLabel(right)));
    for (const row of provisions) {
      evidence.set(row.requirement.id, row);
      const description = row.requirement.observable || row.requirement.verbatim_evidence;
      const group = row.requirement.search_profile?.query === null ? groups[1] : groups[0];
      group.append(new Option(legalLabel(row) + " · " + description.slice(0, 100), row.requirement.id));
    }
    provision.append(...groups.filter(group => group.children.length));
    available = evidence.size > 0;
    element("data-status").textContent = provisions.length + " Article 20 entries available.";
    element("catalogue-status").dataset.state = "ready";
    element("data-details").textContent = (version.ranker === "dense" ? "Semantic search" : "Keyword search") +
      " · Snapshot " + version.snapshot_id + " · Model " + version.model_version + " · Build " + version.build_id;
    element("data-lineage").hidden = false;
    setBusy(false);
  } catch (error) {
    element("catalogue-status").dataset.state = "error";
    element("data-status").textContent = "Active catalogue unavailable. Saved assessments are still accessible.";
    formStatus.textContent = (error as Error).message;
  }
  const identifier = new URLSearchParams(location.search).get("assessment");
  if (identifier && /^[0-9a-f]{24}$/.test(identifier)) {
    try {
      restore(await request<Assessment>("/workspace-api/assessments/" + identifier));
    } catch (error) {
      formStatus.textContent = (error as Error).message;
    }
  }
}

mapPanel.addEventListener("toggle", async () => {
  if (!mapPanel.open || map || mapPanel.dataset.loading) return;
  mapPanel.dataset.loading = "true";
  try {
    map = await setupMap(area => { if (!boundary) { setBounds(area); clearResults(); } });
    element("map-error").textContent = "";
    updateMap();
  } catch (error) {
    element("map-error").textContent = (error as Error).message + " Enter coordinates to continue.";
  } finally {
    delete mapPanel.dataset.loading;
  }
});

function setBoundary(value?: Boundary) {
  boundary = value;
  input("boundary_label").value = value?.label ?? "";
  input("boundary_source").value = value?.source_url ?? "";
  element("boundary-fields").hidden = !value;
  mapPanel.hidden = Boolean(value);
  coordinates.forEach(name => { input(name).readOnly = Boolean(value); });
  boundaryStatus.textContent = value
    ? "The GeoJSON polygon supplies the assessment bounds."
    : "Use WGS 84 longitude and latitude.";
}

boundaryFile.addEventListener("change", async () => {
  const file = boundaryFile.files?.[0];
  if (!file) return;
  clearResults();
  setBoundary();
  setBounds();
  try {
    if (file.size > 2_000_000) throw new Error("Boundary must be at most 2 MB.");
    const geometry = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
    if (boundaryFile.files?.[0] !== file) return;
    if (!geometry || typeof geometry !== "object" || Array.isArray(geometry)) {
      throw new Error("Choose a GeoJSON polygon file.");
    }
    setBoundary({ label: file.name.slice(0, 160), source_url: "", geometry });
  } catch (error) {
    boundaryFile.value = "";
    boundaryStatus.textContent = (error as Error).message;
  }
});

element("remove-boundary").addEventListener("click", () => {
  boundaryFile.value = "";
  setBoundary();
  setBounds();
  clearResults();
  boundaryFile.focus();
});

form.addEventListener("input", event => {
  const target = event.target as HTMLInputElement | HTMLSelectElement;
  if (!target.name) return;
  clearResults();
  if (target === provision) updateLegal(evidence.get(provision.value));
  if (coordinates.includes(target.name)) updateMap();
});
form.addEventListener("reset", () => {
  setBoundary();
  clearResults();
  updateLegal();
  map?.setArea(undefined);
  queueMicrotask(renderAssessmentHeader);
});

const assessmentExamples: {
  button: HTMLButtonElement;
  point: string;
  title: string;
  start?: string;
  end?: string;
  bounds?: BBox;
  boundary?: Omit<Boundary, "geometry"> & { url: string };
  resolution?: string;
  context?: boolean;
}[] = [
  {
    button: element<HTMLButtonElement>("example-cascais"), point: "b", title: "Cascais canopy coverage, 2024",
    start: "2024-01-01", end: "2024-12-31", resolution: "10",
    boundary: {
      label: "Cascais municipality · CAOP 2024.1. Informação geográfica cedida pela Direção-Geral do Território",
      source_url: "https://www.dgterritorio.gov.pt/carta-administrativa-oficial-de-portugal-caop-20241",
      url: cascaisBoundaryUrl,
    },
  },
  {
    button: element<HTMLButtonElement>("example-canopy-shortlist"), point: "b", title: "Urban canopy product shortlist",
    resolution: "100",
  },
  {
    button: element<HTMLButtonElement>("example"), point: "b", title: "Andalusia urban canopy",
    start: "2021-01-01", end: "2024-12-31", resolution: "20", bounds: [-7.5, 36, -1.5, 38.8],
  },
  {
    button: element<HTMLButtonElement>("example-habitat"), point: "a", title: "Habitat condition in western France",
    start: "2019-01-01", end: "2021-12-31", bounds: [-4.9, 44.5, 2, 49.8], context: true,
  },
];

for (const preset of assessmentExamples) {
  preset.button.addEventListener("click", async () => {
    const row = [...evidence.values()].find(({ section }) =>
      section.article === "20" && section.paragraph === "1" && section.point === preset.point);
    if (!row) {
      formStatus.textContent = "The active snapshot does not include the provision for this example.";
      return;
    }
    let presetBoundary: Boundary | undefined;
    if (preset.boundary) {
      const { url, ...metadata } = preset.boundary;
      setBusy(true);
      formStatus.textContent = "Loading the Cascais boundary…";
      try {
        const feature = await request<{ geometry: Boundary["geometry"] }>(url);
        presetBoundary = { ...metadata, geometry: feature.geometry };
      } catch {
        formStatus.textContent = "The preset boundary could not load. Select the preset to retry.";
        return;
      } finally {
        setBusy(false);
      }
    }
    form.reset();
    provision.value = row.requirement.id;
    input("title").value = preset.title;
    input("start").value = preset.start ?? "";
    input("end").value = preset.end ?? "";
    input("resolution").value = preset.resolution ?? "";
    input("strict").checked = Boolean(preset.context);
    contribution.value = preset.context ? "context" : "direct";
    setBounds(preset.bounds);
    setBoundary(presetBoundary);
    element<HTMLDetailsElement>("boundary-panel").open = Boolean(presetBoundary);
    updateLegal(row);
    renderAssessmentHeader();
    input("title").focus({ preventScroll: true });
    element("assessment").scrollIntoView({ block: "start" });
  });
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (busy) return;
  clearResults();
  try {
    const inputs: AssessmentInputs = {
      title: input("title").value.trim(), requirement_id: provision.value,
      ...parseDates(input("start").value, input("end").value),
      bbox: boundary ? undefined : parseBounds(coordinates.map(name => input(name).value)),
      boundary: boundary ? {
        ...boundary, label: input("boundary_label").value.trim(), source_url: input("boundary_source").value.trim(),
      } : undefined,
      max_resolution_m: input("resolution").value ? Number(input("resolution").value) : undefined,
      allow_context: contribution.value === "context", strict_metadata: input("strict").checked,
      top_k: 10,
    };
    setBusy(true);
    formStatus.textContent = "Screening the local catalogue…";
    renderResults(await request<Assessment>("/workspace-api/preview", inputs));
    formStatus.textContent = "";
  } catch (error) {
    formStatus.textContent = (error as Error).message;
  } finally {
    setBusy(false);
  }
});

save.addEventListener("click", async () => {
  if (!current || current.saved_at || busy) return;
  setBusy(true);
  try {
    const data = await request<Assessment>("/workspace-api/assessments", {
      assessment_id: current.id, inputs: current.inputs,
    });
    history.replaceState(null, "", "?assessment=" + data.id);
    renderResults(data, false);
    await loadSaved();
  } catch (error) {
    resultStatus.textContent = (error as Error).message;
  } finally {
    setBusy(false);
  }
});

draft.addEventListener("click", async () => {
  if (!current?.saved_at || (current.brief && !current.brief.needs_refresh) || draft.disabled) return;
  const id = current.id;
  draft.disabled = true;
  briefStatus.textContent = "Selecting cited evidence with the local model…";
  try {
    const brief = await request<Brief>("/workspace-api/assessments/" + id + "/brief", {});
    if (current?.id !== id) return;
    current.brief = brief;
    renderBrief(brief);
  } catch (error) {
    if (current?.id !== id) return;
    briefStatus.textContent = (error as Error).message;
    draft.disabled = false;
  }
});

const hybridForm = element<HTMLFormElement>("hybrid-form");
const hybridCorpus = element<HTMLSelectElement>("hybrid-corpus");
const hybridScope = element<HTMLInputElement>("hybrid-scope");
const hybridStatus = element("hybrid-status");
const hybridResults = element("hybrid-results");
let hybridRequest: AbortController | undefined;
let projectSearch: ProjectSearch | undefined;
const pinActions = new Map<string, HTMLButtonElement>();
const pinDialog = element<HTMLDialogElement>("pin-dialog");
const pinNote = element<HTMLTextAreaElement>("pin-note");
const pinSubmit = element<HTMLButtonElement>("pin-submit");
const pinCancel = element<HTMLButtonElement>("pin-cancel");
const reviewStatus = element("review-status");
const reviewedStatus = element("reviewed-projects-status");
let pendingPin: { assessmentId: string; item: HybridResult; search: ProjectSearch } | undefined;
let updatingPins = false;

function syncPinActions() {
  const target = element("review-target");
  target.hidden = pinActions.size === 0;
  const assessment = current?.saved_at ? current : undefined;
  const compatible = assessment?.version.snapshot_id === projectSearch?.snapshotId;
  target.textContent = !assessment ? "Save or open an assessment to pin a CORDIS finding."
    : !compatible ? "This search and the saved assessment use different catalogue snapshots."
      : "Pin findings to " + assessment.inputs.title + ".";
  for (const [id, button] of pinActions) {
    const pinned = assessment?.reviewed_projects?.some(project => project.id === id);
    button.textContent = pinned ? "Pinned to assessment" : "Pin to assessment";
    button.disabled = Boolean(pinned || !assessment || !compatible || updatingPins);
  }
}

function reviewedProjectUrl(assessmentId: string, projectId: string) {
  return "/workspace-api/assessments/" + assessmentId + "/reviewed-projects/" + encodeURIComponent(projectId);
}

function applyReviewedProjects(data: Assessment) {
  if (current?.id !== data.id) return;
  current.reviewed_projects = data.reviewed_projects;
  renderReviewedProjects();
  syncPinActions();
}

function renderReviewedProjects() {
  const list = element("reviewed-projects-list");
  const projects = current?.reviewed_projects ?? [];
  list.replaceChildren();
  element("reviewed-projects-empty").hidden = projects.length > 0;
  reviewedStatus.textContent = "";
  if (!current?.saved_at) return;
  const assessmentId = current.id;
  for (const project of projects) {
    const card = node("article");
    card.className = "result-detail";
    card.append(node("h5", project.title));
    for (const excerpt of project.excerpts) {
      const quote = node("blockquote", excerpt.text);
      quote.className = "search-excerpt";
      const figure = node("figure");
      figure.append(node("figcaption", excerpt.field), quote);
      card.append(figure);
    }
    if (project.note) card.append(node("p", "Analyst note · " + project.note));
    const actions = node("div");
    actions.className = "workspace-actions";
    const remove = node("button", "Remove pin");
    remove.type = "button";
    remove.setAttribute("aria-label", "Remove pin for " + project.title);
    remove.addEventListener("click", async () => {
      if (updatingPins) return;
      remove.disabled = true;
      updatingPins = true;
      syncPinActions();
      try {
        const saved = await request<Assessment>(reviewedProjectUrl(assessmentId, project.id), undefined, undefined, "DELETE");
        applyReviewedProjects(saved);
        if (current?.id === assessmentId) {
          reviewedStatus.textContent = "Finding removed from the brief.";
          element("reviewed-projects-heading").focus({ preventScroll: true });
        }
      } catch (error) {
        reviewedStatus.textContent = (error as Error).message;
      } finally {
        remove.disabled = false;
        updatingPins = false;
        syncPinActions();
      }
    });
    actions.append(source(project.source_url, "Open CORDIS record"), remove);
    card.append(actions);
    list.append(card);
  }
}

function resetHybridResults() {
  hybridResults.replaceChildren();
  pinActions.clear();
  projectSearch = undefined;
  reviewStatus.textContent = "";
  syncPinActions();
}

pinCancel.addEventListener("click", () => pinDialog.close());
pinDialog.addEventListener("cancel", event => { if (updatingPins) event.preventDefault(); });
element<HTMLFormElement>("pin-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (!pendingPin || updatingPins || current?.id !== pendingPin.assessmentId) return;
  const { assessmentId, item, search } = pendingPin;
  const status = element("pin-status");
  updatingPins = pinSubmit.disabled = pinCancel.disabled = true;
  status.textContent = "Saving CORDIS source excerpts…";
  try {
    const saved = await request<Assessment>(reviewedProjectUrl(assessmentId, item.id), {
      query: search.query, index_id: search.indexId, evidence_sha256: item.evidence_sha256, note: pinNote.value,
    }, undefined, "PUT");
    applyReviewedProjects(saved);
    pinDialog.close();
    if (current?.id === assessmentId) {
      reviewStatus.textContent = "Finding pinned. It will appear in the exported brief.";
      reviewStatus.tabIndex = -1;
      reviewStatus.focus({ preventScroll: true });
    }
  } catch (error) {
    status.textContent = (error as Error).message;
  } finally {
    updatingPins = pinSubmit.disabled = pinCancel.disabled = false;
    syncPinActions();
  }
});

const criterionRatings = {
  meets: ["Meets", "meets"],
  misses: ["Misses", "fails"],
  unknown: ["Undocumented", "unknown"],
} as const;

function hybridCard(item: HybridResult): HTMLElement {
  const card = node("article");
  card.className = "hybrid-result";
  const header = node("div");
  header.className = "record-heading";
  const title = node("h3");
  title.append(source(item.source_url, item.title));
  const role = node("span", item.role === "direct" ? "Direct match" : "Supporting evidence");
  role.className = "rating " + (item.role === "direct" ? "meets" : "partial");
  header.append(title, role);
  const note = node("p", item.scope_note);
  note.className = "result-intro";
  const citation = node("details");
  citation.className = "source-passage";
  const passage = node("blockquote", item.evidence.text);
  passage.className = "search-excerpt";
  citation.append(node("summary", "Source passage · " + item.evidence.field), passage);
  card.append(header, note, citation);
  const checks = node("dl");
  checks.className = "search-criteria";
  for (const criterion of item.criteria) {
    const check = node("div");
    const [label, modifier] = criterionRatings[criterion.status];
    const badge = node("span", label);
    badge.className = "rating " + modifier;
    const heading = node("dt", criterion.name);
    heading.append(badge);
    const detail = node("dd");
    detail.append(node("p", "Requested · " + criterion.requested));
    if (criterion.documented) detail.append(node("p", "Documented · " + criterion.documented));
    if (criterion.field && criterion.excerpt && criterion.excerpt !== item.evidence.text) {
      const citation = node("details");
      const quote = node("blockquote", criterion.excerpt);
      quote.className = "search-excerpt";
      citation.append(node("summary", "Source text · " + criterion.field), quote);
      detail.append(citation);
    } else if (criterion.field && criterion.field !== item.evidence.field) {
      detail.append(node("p", "Source · " + criterion.field));
    }
    check.append(heading, detail);
    checks.append(check);
  }
  card.append(checks);
  const search = projectSearch;
  if (item.evidence_sha256 && search) {
    const button = node("button", "Pin to assessment");
    button.type = "button";
    button.addEventListener("click", () => {
      if (!current?.saved_at || current.version.snapshot_id !== search.snapshotId || updatingPins) return;
      pendingPin = { assessmentId: current.id, item, search };
      element("pin-context").textContent = item.title + " → " + current.inputs.title;
      element("pin-status").textContent = "";
      pinNote.value = "";
      pinDialog.showModal();
    });
    pinActions.set(item.id, button);
    card.append(button);
  }
  return card;
}

hybridForm.addEventListener("input", () => {
  hybridRequest?.abort();
  element<HTMLButtonElement>("hybrid-submit").disabled = false;
  resetHybridResults();
  hybridStatus.textContent = "";
  element("hybrid-scope-label").hidden = hybridCorpus.value !== "eo";
});

element("example-research").addEventListener("click", () => {
  hybridCorpus.value = "projects";
  const query = element<HTMLInputElement>("hybrid-query");
  query.value = "Find Urban ReLeaf research on citizen observations and urban greening in European cities.";
  hybridForm.dispatchEvent(new Event("input", { bubbles: true }));
  query.focus({ preventScroll: true });
  element("local-search").scrollIntoView({ block: "start" });
});

hybridForm.addEventListener("submit", async event => {
  event.preventDefault();
  hybridRequest?.abort();
  const controller = new AbortController();
  hybridRequest = controller;
  const button = element<HTMLButtonElement>("hybrid-submit");
  button.disabled = true;
  resetHybridResults();
  hybridStatus.textContent = "Searching local evidence… The first search may need to build the index.";
  try {
    const useScope = hybridCorpus.value === "eo" && hybridScope.checked;
    const scope = useScope ? {
      ...parseDates(input("start").value, input("end").value),
      bbox: parseBounds(coordinates.map(name => input(name).value)),
    } : {};
    const query = element<HTMLInputElement>("hybrid-query").value.trim();
    const corpus = hybridCorpus.value;
    const data = await request<HybridResponse>("/workspace-api/search", {
      query, corpus, top_k: 5, ...scope,
    }, controller.signal);
    if (controller.signal.aborted) return;
    const area = data.interpreted_area ? " Estimated search area · " + data.interpreted_area + "." : "";
    const interpreted = data.interpreted_query
      ? (data.query_language ? " English search text · " : " Interpreted terms · ") + data.interpreted_query
      : "";
    const cadence = data.interpreted_cadence ? " Output cadence · " + data.interpreted_cadence + "." : "";
    const alternatives = data.alternatives;
    const direct = data.results.filter(item => item.role === "direct").length;
    const matchSummary = data.status === "no_good_match"
      ? "No good match. " + (data.message ?? "")
      : direct + " direct · " + (data.results.length - direct) + " supporting.";
    hybridStatus.textContent = matchSummary + area + interpreted + cadence;
    if (corpus === "projects") {
      projectSearch = { query, snapshotId: data.snapshot_id, indexId: data.index_id };
    }
    hybridResults.append(...data.results.map(hybridCard));
    syncPinActions();
    if (alternatives.length) {
      const section = node("section");
      const heading = node("h3", "Related products with criterion gaps");
      heading.id = "hybrid-alternatives";
      section.setAttribute("aria-labelledby", heading.id);
      section.append(heading, ...alternatives.map(hybridCard));
      hybridResults.append(section);
    }
  } catch (error) {
    if (!controller.signal.aborted) hybridStatus.textContent = (error as Error).message;
  } finally {
    if (hybridRequest === controller) button.disabled = false;
  }
});

for (const button of flow.querySelectorAll<HTMLButtonElement>("[data-go]")) {
  button.addEventListener("click", () => showStep(button.dataset.go as Step));
}

element("start-assessment").addEventListener("click", () => {
  showMode(false);
  if (current?.saved_at && !fields.disabled) form.reset();
  showStep("requirement");
  if (!fields.disabled) input("title").focus({ preventScroll: true });
});

openExample.addEventListener("click", () => {
  if (!showingExample) liveStep = activeStep;
  showMode(true);
  showStep("requirement");
  void loadExample();
});
element("kauniainen-retry").addEventListener("click", () => { void loadExample(); });
element("return-assessment").addEventListener("click", () => {
  showMode(false);
  showStep(liveStep);
});

document.querySelector('a[href="#saved"]')?.addEventListener("click", () => {
  element<HTMLDetailsElement>("saved").open = true;
});

if (examplePreview) {
  document.body.dataset.examplePreview = "";
  element("saved").hidden = true;
  document.querySelector<HTMLElement>(".workspace-heading")!.hidden = true;
  document.querySelector<HTMLElement>('.nav-links a[href="#saved"]')!.hidden = true;
  document.querySelector<HTMLAnchorElement>(".brand")!.href = "?example=kauniainen";
  showMode(true);
  void loadExample();
} else {
  void start();
}
