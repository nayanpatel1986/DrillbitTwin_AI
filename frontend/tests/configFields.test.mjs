import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { ALERT_FIELDS, DEFAULT_TAB, NOT_SHOWN, RIG_GROUPS, TAB_GROUPS, WELL_GROUPS, applyForm, changedFields, diffKeys, groupKeys, resolveTab, toForm } from '../src/components/Analytics/rig/configFields.js';

const rigGroups = Object.values(RIG_GROUPS).flat();
const source = readFileSync(new URL('../../backend/services/drilling_analytics.py', import.meta.url), 'utf8');
const block = source.slice(source.indexOf('DEFAULT_CONFIG: Dict'), source.indexOf('OPERATION_LABELS')).replace(/#.*$/gm, '');
const backendKeys = [...block.matchAll(/"(\w+)":/g)].map(m => m[1]);

test('every backend setting is on exactly one side: well or rig', () => {
    const well = groupKeys(WELL_GROUPS), rig = groupKeys(rigGroups);
    assert.ok(backendKeys.length > 80);
    assert.deepEqual(well.filter(k => rig.includes(k)), []);
    // unit_verification has its own card on Ratings & sensors; the alerts tab repeats a few limits of the other tabs
    const alerts = Object.keys(ALERT_FIELDS).filter(k => !well.includes(k) && !rig.includes(k));
    assert.deepEqual([...well, ...rig, ...alerts, ...NOT_SHOWN, 'unit_verification'].sort(), [...backendKeys].sort());
});

test('saving one tab keeps every value of the other tabs', () => {
    const effective = { target: 1, stand_length_m: 28, wob_on: 1, wob_off: 0.5, targets: { target_rop: 10, torque_limit: 40 }, connection_target_min: 5, active_tanks: ['tank1'], section_targets: { 8.5: { av_min_mps: 0.6 } }, risk_matrix: null, flow_out_cal: [[0, 0], [100, 1600]] };
    const form = { ...toForm(effective, WELL_GROUPS), 'targets.target_rop': '22', connection_target_min: '' };
    const saved = toForm(effective, WELL_GROUPS);
    const { payload } = applyForm(effective, form, WELL_GROUPS, changedFields(form, saved));
    assert.deepEqual(payload, { ...effective, targets: { target_rop: 22, torque_limit: 40 }, connection_target_min: null });
    assert.equal(effective.targets.target_rop, 10);
});

test('an unchanged form round-trips', () => {
    const effective = { slips_in_codes: [0, 2], flow_out_cal: [[0, 0], [100, 1600]], stand_length_m: 28, risk_matrix: { likelihood_bands: [25, 50, 75], consequence: { loss: 'High' }, reference: 'X' }, targets: {} };
    const { payload } = applyForm(effective, toForm(effective, rigGroups), rigGroups);
    for (const k of Object.keys(effective)) assert.deepEqual(payload[k], effective[k], k);
});

test('invalid entries are refused', () => {
    const run = (groups, edit, base = {}) => applyForm(base, { ...toForm(base, groups), ...edit }, groups, Object.keys(edit)).error;
    assert.match(run(rigGroups, { wob_on: '1', wob_off: '2' }), /must not exceed/);
    assert.match(run(rigGroups, { wob_on: '1' }, { wob_off: 2 }), /must not exceed/);
    assert.match(run(rigGroups, { stand_length_m: '-1' }), /0 or more/);
    assert.match(run(rigGroups, { flow_out_cal: '0:0' }), /two pairs/);
    assert.match(run(rigGroups, { slips_in_codes: 'a' }), /numbers/);
    assert.match(run(rigGroups, { risk_matrix: { bands: '50, 25, 75', consequence: { loss: 'High' }, reference: '' } }), /Risk matrix/);
    assert.match(run(WELL_GROUPS, { ssi_watch: '2', ssi_alert: '1' }), /must not exceed/);
});

test('tabs: old links still resolve, unknown names do not', () => {
    assert.equal(resolveTab('Thresholds'), 'Detection rules');
    assert.equal(resolveTab('Records'), 'Records');
    assert.equal(resolveTab('nope'), null);
    assert.equal(TAB_GROUPS[0].tabs[0], DEFAULT_TAB);
    assert.deepEqual(diffKeys({ a: 1, b: null }, { a: 2 }), ['a']);
});
