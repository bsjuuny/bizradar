-- Closes two onboarding holes in the Phase 1 policies:
--   1. approval_status defaulted to 'APPROVED', so a direct INSERT that omitted the
--      column skipped the approval gate;
--   2. company_members_insert_own only checked user_id, so anyone who knew a company's
--      id could join it as owner and read/update it.
-- Authenticated users can no longer insert into either table. Onboarding goes through
-- create_company(), which creates the PENDING company and its owner together.
-- Same approach as the self-hosted copy's local SQL (create_local_company).
-- Existing rows are not touched: review companies with more than one member, and
-- APPROVED companies nobody approved, after applying this.

alter table companies alter column approval_status set default 'PENDING';

revoke insert on companies, company_members from anon, authenticated;
drop policy if exists companies_insert_authenticated on companies;
drop policy if exists company_members_insert_own on company_members;

create function public.create_company(
  p_name text,
  p_size_band text,
  p_industry text default null,
  p_region text default null,
  p_business_type text default null,
  p_founded_year integer default null
) returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  uid uuid := auth.uid();
  cid uuid;
begin
  if uid is null then
    raise exception 'Authentication required' using errcode = '42501';
  end if;
  -- One company per user: serialize concurrent submits from the same user.
  perform pg_advisory_xact_lock(hashtextextended(uid::text, 0));
  if exists (select 1 from public.company_members where user_id = uid) then
    raise exception 'Company already exists';
  end if;
  if coalesce(length(trim(p_name)), 0) not between 1 and 200 then
    raise exception 'Invalid company name';
  end if;
  insert into public.companies
    (name, size_band, industry, region, business_type, founded_year, approval_status)
  values
    (trim(p_name), p_size_band, p_industry, p_region, p_business_type, p_founded_year, 'PENDING')
  returning id into cid;
  insert into public.company_members (user_id, company_id, role) values (uid, cid, 'owner');
  return cid;
end
$$;

revoke all on function public.create_company(text, text, text, text, text, integer)
  from public, anon;
grant execute on function public.create_company(text, text, text, text, text, integer)
  to authenticated;
