-- Supplier lateness from goods receipts already booked. On-time receipts count as 0 days late.
-- Sample: purchase_receipt rows on plant 'live'. Reproduce: python -m ctb.kpis
select
  r.supplier,
  s.supplier_name,
  count(*) as deliveries,
  sum(case when r.days_late > 0 then 1 else 0 end) as late_deliveries,
  round(100.0 * sum(case when r.days_late > 0 then 1 else 0 end) / count(*), 1) as late_pct,
  round(avg(r.days_late), 2) as avg_days_late,
  round(avg(case when r.days_late > 0 then r.days_late end), 2) as avg_days_late_when_late
from purchase_receipt r
join supplier s on s.name = r.supplier
where r.plant = 'live'
group by r.supplier, s.supplier_name
order by avg_days_late desc, r.supplier;
