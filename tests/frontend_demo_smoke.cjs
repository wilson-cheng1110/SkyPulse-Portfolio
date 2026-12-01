// Exercise the actual schematic renderer and arrival empty-state copy without a browser.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const element = {innerHTML: '', classList: {add() {}, remove() {}}};
const context = vm.createContext({localDemo: true, localStorage: {getItem() { return null; }},
    document: {addEventListener() {}, querySelectorAll() {return [];}, getElementById() {return element;}}});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../frontend/journey.js'), 'utf8'), context);
for (const arrival of [false, true]) {
    vm.runInContext(`currentFlightData = {is_arrival:${arrival}, flight:{origin:'SIN',destination:'SIN',dest_city:'Singapore'}}; setMapMode('ground')`, context);
    assert.ok(element.innerHTML.includes(arrival ? 'Hong Kong International Airport → Central' : 'Central → Hong Kong International Airport'));
    vm.runInContext("setMapMode('flight')", context);
    assert.ok(element.innerHTML.includes(arrival ? 'Singapore → Hong Kong' : 'Hong Kong → Singapore'));
}
vm.runInContext("renderArrivalInfo({time:'12:00'})", context);
assert.ok(element.innerHTML.includes('Not provided'));
assert.ok(element.innerHTML.includes('Not modelled'));
console.log('PASS: 4 directional route states and 2 arrival empty labels');
