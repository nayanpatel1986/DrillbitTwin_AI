import assert from 'node:assert/strict';
import test from 'node:test';
import { NO_DATA, alarmLevel, alarmTone, formatReading, runState } from '../src/display.js';

test('a missing reading is never zero, stopped or in alarm', () => {
    for (const v of [null, undefined, '']) {
        assert.equal(formatReading(v, 1), '--');
        assert.equal(runState(v).label, NO_DATA);
        assert.equal(runState(v).tone, 'none');
        assert.equal(alarmLevel(v, { lowLow: 10, low: 20, high: 80, highHigh: 90 }, 'spp'), null);
    }
});

test('a real zero is a reading and means stopped', () => {
    assert.equal(formatReading(0, 1), '0.0');
    assert.equal(runState(0).label, 'STOPPED');
    assert.equal(runState(0).tone, 'off');
    assert.equal(runState(60).tone, 'ok');
});

test('amber is for warnings, red for critical limits', () => {
    const tone = v => alarmTone(alarmLevel(v, { lowLow: 10, low: 20, high: 80, highHigh: 90 }, 'spp'));
    assert.equal(tone(95), 'alarm');
    assert.equal(tone(85), 'warn');
    assert.equal(tone(15), 'warn');
    assert.equal(tone(5), 'alarm');
    assert.ok(!['warn', 'alarm'].includes(tone(50)));
});

test('a cleared limit (null) never raises an alarm', () => {
    assert.equal(alarmLevel(50, { highHigh: null, high: null, low: null, lowLow: null }, 'STP_PRS'), null);
    assert.equal(alarmLevel(-5, { highHigh: null, high: '', low: null }, 'STP_PRS'), null);
    assert.equal(alarmLevel(50, { highHigh: null, high: 40 }, 'STP_PRS'), 'H');
});
