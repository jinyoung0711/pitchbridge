-- db/seed.sql
-- 다시 실행하면 아래 값으로 되돌아간다.
INSERT INTO core.source_spec (source, valid_from, valid_to, plate_plane_y_ft, side_sign, note) VALUES
  ('statcast', '2015-01-01', '2026-01-01', 17 / 12.0, 1, '홈플레이트 앞면'),
  ('statcast', '2026-01-01', 'infinity', 8.5 / 12.0, 1, '2026년부터 중간면으로 변경'),
  ('trackman', '2015-01-01', 'infinity', 17 / 12.0, -1, '앞면, PlateLocSide 부호 반대')
ON CONFLICT (source, valid_from) DO UPDATE SET
  valid_to = EXCLUDED.valid_to, plate_plane_y_ft = EXCLUDED.plate_plane_y_ft,
  side_sign = EXCLUDED.side_sign, note = EXCLUDED.note;

INSERT INTO core.abs_rule
  (rule_id, top_pct, bottom_pct, width_cm, check_back_plane, back_drop_cm, ball_edge_counts, note) VALUES
  ('mlb_2026', 0.5350, 0.2700, 43.18, false, 0, true, 'MLB ABS 챌린지 존'),
  ('kbo_2024', 0.5635, 0.2764, 47.18, true, 1.5, true, 'KBO ABS 도입 첫해'),
  ('kbo_2026', 0.5575, 0.2704, 47.18, true, 1.5, true, '2025년에 0.6%p 하향, 2026년 유지')
ON CONFLICT (rule_id) DO UPDATE SET
  top_pct = EXCLUDED.top_pct, bottom_pct = EXCLUDED.bottom_pct, width_cm = EXCLUDED.width_cm,
  check_back_plane = EXCLUDED.check_back_plane, back_drop_cm = EXCLUDED.back_drop_cm,
  ball_edge_counts = EXCLUDED.ball_edge_counts, note = EXCLUDED.note;

INSERT INTO core.pitch_type_map (source, raw_code, std_code) VALUES
  ('statcast', 'FF', 'FF'), ('statcast', 'SI', 'SI'), ('statcast', 'FC', 'FC'),
  ('statcast', 'SL', 'SL'), ('statcast', 'ST', 'ST'), ('statcast', 'SV', 'SV'),
  ('statcast', 'CU', 'CU'), ('statcast', 'KC', 'CU'), ('statcast', 'CS', 'CU'),
  ('statcast', 'CH', 'CH'), ('statcast', 'FS', 'FS'), ('statcast', 'FO', 'FS'),
  ('statcast', 'KN', 'KN'), ('statcast', 'FA', 'OTHER'), ('statcast', 'EP', 'OTHER'),
  ('statcast', 'SC', 'OTHER'), ('statcast', 'PO', 'OTHER'),
  ('trackman', 'Four-Seam', 'FF'), ('trackman', 'Sinker', 'SI'), ('trackman', 'Cutter', 'FC'),
  ('trackman', 'Slider', 'SL'), ('trackman', 'Curveball', 'CU'), ('trackman', 'Changeup', 'CH'),
  ('trackman', 'Splitter', 'FS'), ('trackman', 'Other', 'OTHER')
ON CONFLICT (source, raw_code) DO UPDATE SET std_code = EXCLUDED.std_code;
