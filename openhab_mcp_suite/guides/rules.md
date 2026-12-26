# Writing openHAB rules

Triggers are given separately, in Rules DSL syntax. The script is only the body.

## JavaScript (openHAB 5, GraalJS) - good default
```js
const lamp = items.Flur_Licht;            // or items.getItem('Flur_Licht')
if (items.Flur_Bewegung.state === 'ON' && lamp.state !== 'ON') lamp.sendCommand('ON');
items.Wohnzimmer_Temperatur.numericState  // number without unit
items.Flur_Licht.sendCommandIfDifferent('OFF');
setTimeout(() => items.Flur_Licht.sendCommand('OFF'), 180000);   // 3 minutes
console.info('text');                     // goes to openhab.log
// event.itemName, event.newState, event.oldState, event.receivedCommand
```

## Python (GraalPy, Python 3)
```python
from openhab import Registry

lamp = Registry.getItem("Flur_Licht")
if str(Registry.getItemState("Flur_Bewegung")) == "ON":
    lamp.sendCommandIfDifferent("ON")
```

## Rules DSL
```java
if (Flur_Bewegung.state == ON) Flur_Licht.sendCommand(ON)
val temp = (Wohnzimmer_Temperatur.state as Number).doubleValue
```

## Habits that avoid trouble
- `changed` instead of `received update` unless every repetition matters.
- `sendCommandIfDifferent` prevents loops and useless radio traffic.
- Units matter: in Rules DSL compare `Bad_Feuchte.state > 70|"%"`. Without the unit 80 % counts as 0.8.
- A state can be NULL or UNDEF: check before calculating.
- One purpose per rule. Name it after what it does.
- After saving: `run_rule` with `expect`, or `simulate_state` on the trigger item.
