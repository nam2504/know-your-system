/**
 * CANONICAL KNOWLEDGE MODEL
 * =========================
 * The single normalized shape that EVERY source (YAML, Markdown, tree-sitter,
 * OpenAPI, proto) is parsed into, BEFORE validation/resolution/graph-building.
 *
 * This is NOT an intermediate representation that gets discarded — it is the
 * long-lived canonical form. Multiple parsers emit it; multiple generators read it.
 *
 * Three invariants that make this model "canonical" (not just parsed JSON):
 *   1. Every reference is a fully-qualified canonical id (prefix included).
 *      Authoring shorthand like `service: segment-api` is expanded to
 *      `service.segment-api` by the Normalizer.
 *   2. Only FORWARD edges exist here. No backlinks, no graph — those are generated.
 *   3. References are NOT yet checked for existence. Structural validation runs
 *      before this stage; semantic validation (ref existence, cycles) runs AFTER.
 *
 * Pipeline position (canonical order — see KAS §4; semantic validation runs
 * AFTER Resolve, because ref-existence cannot be checked before refs are resolved):
 *   Parse -> Normalize -> [CanonicalModel] -> Validate(structural, on raw YAML pre-Normalize)
 *          -> Resolve -> Validate(semantic) -> Index -> Generate
 *                              ^ this file
 */

/**
 * SCHEMA-DERIVED (ADR-6): the canonical list of entity types lives in
 * `schema/_common.schema.json` (enum). This union is GENERATED from it into
 * `generated/types/*.generated.ts` and MUST NOT be hand-edited — see ADR-6.
 * Shown inline here only as the current expected shape.
 */
export type EntityType =
  | "architecture" | "service" | "flow" | "step" | "runbook"
  | "metric" | "alert" | "dashboard" | "topic" | "table"
  | "api" | "storage" | "external" | "repository" | "owner";

/**
 * A canonical id, e.g. "service.segment-api". Always prefix-qualified.
 *
 * BRANDED (not just `string`): this prevents passing a `title`/`file`/plain
 * string where a CanonicalId is expected — caught at compile time, zero runtime
 * cost. Brand does NOT assert the id exists (that is semantic validation, ADR-6)
 * nor that it is well-formed beyond the type boundary — construct via
 * `CanonicalId.parse()` at the parser seam, which is the only place raw strings
 * cross into branded ids.
 */
export type CanonicalId = string & { readonly __canonicalId: unique symbol };

export const CanonicalId = {
  /**
   * The single sanctioned string -> CanonicalId boundary. Call at the parser
   * seam only. Pattern/prefix rules are owned by `schema/_common.schema.json`;
   * this is a type-level cast plus (optionally) a format assertion.
   */
  parse(raw: string): CanonicalId {
    return raw as CanonicalId;
  },
};

export interface CodeRef {
  repository: CanonicalId;
  file: string;
  line?: number;
  endLine?: number;
  commit?: string;
}

export interface SourceProvenance {
  /** Which parser produced this entity — enables incremental rebuild later. */
  parser: "yaml" | "markdown" | "tree-sitter" | "openapi" | "proto";
  /** Absolute-from-repo-root path of the file this entity came from. */
  file: string;
  /** true = human wrote it; false = extracted from code. Drives merge policy. */
  authored: boolean;
}

/**
 * The canonical entity. All parsers converge to this.
 * `fields` holds the type-specific payload already normalized (ids expanded,
 * inline flow-steps lifted into their own step entities, etc).
 * `edges` is the flat, uniform, FORWARD-only adjacency emitted by normalization —
 * generators build graph.json and backlinks.json purely from this, so they never
 * need to know per-entity field names.
 */
export interface CanonicalEntity {
  id: CanonicalId;
  type: EntityType;
  title: string;
  description?: string;
  owner?: CanonicalId;
  status?: "draft" | "active" | "deprecated" | "archived";
  tags: string[];

  /** Type-specific structured payload (validated against the entity schema). */
  fields: Record<string, unknown>;

  /**
   * Uniform forward edges. Example emitted for a flow step:
   *   { rel: "uses",  from: "step.build-segment.s1", to: "service.segment-api" }
   *   { rel: "emits", from: "step.build-segment.s1", to: "topic.segment-created" }
   * The Normalizer is the ONLY place edges are produced, from authored fields.
   */
  edges: CanonicalEdge[];

  /** Optional narrative attached from a sibling .md file. Explanation only. */
  narrative?: { file: string; markdown: string };

  provenance: SourceProvenance;
}

/**
 * SCHEMA-DERIVED (ADR-6): edge relations live in `schema/_common.schema.json`
 * (enum) and are GENERATED into `generated/types/*.generated.ts`. Do not hand-edit.
 */
export type EdgeRel =
  | "owns" | "depends-on" | "implements" | "contains" | "uses"
  | "emits" | "consumes" | "reads" | "writes" | "records"
  | "monitors" | "points-to" | "references" | "belongs-to" | "next";

export interface CanonicalEdge {
  rel: EdgeRel;
  from: CanonicalId;
  to: CanonicalId;
  /** For step.next loops: marks an intentional cycle so the validator won't warn. */
  loop?: boolean;
}

/**
 * The whole knowledge base after normalization — the input to validation/graph.
 * A flat map keyed by canonical id guarantees O(1) lookup and makes duplicate-id
 * detection trivial (two entities can't share a key).
 *
 * IMMUTABLE (ADR-10): each pipeline stage returns a NEW model, never mutates.
 * Parse→v1, Resolve→v2, etc. Enforced at the type level with ReadonlyMap +
 * Readonly<CanonicalEntity>, and at runtime with a single deepFreeze at Parse output.
 * Only `packages/parser` may read YAML; every other stage reads only this model.
 */
export interface CanonicalModel {
  readonly entities: ReadonlyMap<CanonicalId, Readonly<CanonicalEntity>>;
  /** All edges flattened across entities, for graph/backlink generation. */
  readonly edges: readonly CanonicalEdge[];
}

/**
 * Resolve never guesses (ADR-11). A missing PREFIX is expanded deterministically
 * by the Normalizer (`segment-api` → `service.segment-api`). A SLUG that matches
 * multiple entities is an error, never a fuzzy pick.
 */
export class AmbiguousReferenceError extends Error {
  constructor(
    public readonly ref: string,
    public readonly candidates: CanonicalId[],
  ) {
    super(`Ambiguous reference "${ref}" matches: ${candidates.join(", ")}`);
    this.name = "AmbiguousReferenceError";
  }
}

/* -------------------------------------------------------------------------- */
/* Parser contract — the DI seam. Every source type implements this.          */
/* Adding OpenAPI/proto/tree-sitter later = new class, zero downstream change. */
/* -------------------------------------------------------------------------- */

export interface ParseResult {
  entities: CanonicalEntity[];
  /** Non-fatal notes surfaced to the build report. */
  warnings: string[];
}

export interface KnowledgeSourceParser {
  /** Stable name for logs/provenance, e.g. "yaml", "openapi". */
  readonly name: string;
  /** Return true if this parser handles the given file. */
  canParse(filePath: string): boolean;
  /** Parse one file into canonical entities (ids already expanded). */
  parse(filePath: string, content: string): ParseResult;
}
