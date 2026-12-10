// @vitest-environment node
//
// Company onboarding RLS, run against the real migration SQL on an in-memory Postgres
// (PGlite). Supabase's auth schema, roles and default privileges are stubbed, so this is
// not a substitute for supabase/tests/test_rls_phase1.py on a linked project.
import { readFileSync } from "node:fs";
import path from "node:path";
import { PGlite } from "@electric-sql/pglite";
import { beforeAll, describe, expect, it } from "vitest";

const MIGRATIONS = path.resolve(import.meta.dirname, "../../../../supabase/migrations");

const A = "00000000-0000-0000-0000-00000000000a";
const B = "00000000-0000-0000-0000-00000000000b";
const C = "00000000-0000-0000-0000-00000000000c";

const db = new PGlite();
let companyA = "";

function migration(name: string): string {
  return readFileSync(path.join(MIGRATIONS, name), "utf8").replace(/create extension[^;]*;/gi, "");
}

async function as(role: "authenticated" | "anon", user: string, sql: string) {
  await db.exec(`set app.uid='${user}'; set role ${role}`);
  try {
    const result = await db.query<Record<string, unknown>>(sql);
    return { ok: true as const, rows: result.rows };
  } catch (error) {
    return { ok: false as const, error: (error as Error).message };
  } finally {
    await db.exec("reset role");
  }
}

beforeAll(async () => {
  await db.exec(`
    create role anon nologin;
    create role authenticated nologin;
    create role service_role nologin bypassrls;
    alter default privileges in schema public grant all on tables to anon, authenticated;
    alter default privileges in schema public grant execute on functions to anon, authenticated;
    create schema extensions;
    create schema auth;
    create table auth.users (id uuid primary key);
    create function auth.uid() returns uuid language sql stable
      as $$ select nullif(current_setting('app.uid', true), '')::uuid $$;
    grant usage on schema auth to anon, authenticated;
    create function extensions.moddatetime() returns trigger language plpgsql
      as $$ begin return new; end $$;
  `);
  await db.exec(migration("20260807120000_phase1_company_profile.sql"));
  await db.exec(migration("20260807130000_phase1_grants.sql"));
  // The company columns from phase 5, without its unrelated opportunity tables.
  await db.exec(`
    alter table companies add column budget_min numeric, add column budget_max numeric,
      add column experience_years int not null default 0,
      add column qualifications text[] not null default '{}'
  `);
  await db.exec(migration("20260809030000_company_approval_status.sql"));
  await db.exec(migration("20260809031000_fix_approval_status_grant.sql"));
  await db.exec(migration("20261210090000_company_onboarding_rpc.sql"));
  await db.exec(`insert into auth.users values ('${A}'), ('${B}'), ('${C}')`);
}, 60_000);

describe("company onboarding", () => {
  it("creates a PENDING company with the caller as owner", async () => {
    const created = await as("authenticated", A, "select create_company('A Co', '1-5') as id");
    expect(created.ok).toBe(true);
    companyA = created.ok ? String(created.rows[0].id) : "";

    const mine = await as(
      "authenticated",
      A,
      "select c.id, c.approval_status, m.role from companies c join company_members m on m.company_id = c.id",
    );
    expect(mine).toEqual({
      ok: true,
      rows: [{ id: companyA, approval_status: "PENDING", role: "owner" }],
    });
  });

  it("refuses a second company for the same user", async () => {
    const again = await as("authenticated", A, "select create_company('A2', '1-5')");
    expect(again.ok).toBe(false);
  });

  it("does not let a user insert a company, approved by default or otherwise", async () => {
    for (const sql of [
      "insert into companies (name, size_band) values ('B Co', '1-5')",
      "insert into companies (name, size_band, approval_status) values ('B Co', '1-5', 'APPROVED')",
    ]) {
      expect((await as("authenticated", B, sql)).ok).toBe(false);
    }
  });

  it("does not let a user join someone else's company by its id", async () => {
    const join = await as(
      "authenticated",
      C,
      `insert into company_members (user_id, company_id, role) values ('${C}', '${companyA}', 'owner')`,
    );
    expect(join.ok).toBe(false);
    expect(await as("authenticated", C, "select name from companies")).toEqual({
      ok: true,
      rows: [],
    });
  });

  it("does not let an owner approve their own company", async () => {
    const approve = await as(
      "authenticated",
      A,
      "update companies set approval_status = 'APPROVED'",
    );
    expect(approve.ok).toBe(false);
  });

  it("still lets an owner edit the profile", async () => {
    expect((await as("authenticated", A, "update companies set name = 'A Co 2'")).ok).toBe(true);
  });

  it("is not callable without a signed-in user", async () => {
    expect((await as("anon", "", "select create_company('x', '1-5')")).ok).toBe(false);
    expect((await as("authenticated", "", "select create_company('x', '1-5')")).ok).toBe(false);
  });

  it("defaults a new row to PENDING even for a privileged insert", async () => {
    const row = await db.query<{ approval_status: string }>(
      "insert into companies (name, size_band) values ('ops', '1-5') returning approval_status",
    );
    expect(row.rows[0].approval_status).toBe("PENDING");
  });
});
