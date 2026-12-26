# Items and the semantic model

Location > Equipment > Point. Location and equipment are Groups, points are ordinary items.

```
Group  gEG            "Erdgeschoss"          ["GroundFloor"]
Group  Kueche         "Küche"         (gEG)  ["Kitchen"]
Group  Kueche_Lampe   "Deckenlampe"   (Kueche) ["Pendant"]
Dimmer Kueche_Licht   "Helligkeit [%d %%]" (Kueche_Lampe) ["Control","Brightness"]
Number:Temperature Kueche_Temperatur "Temperatur [%.1f %unit%]" (Kueche) ["Measurement","Temperature"]
```

- Names: Room_Device_Function, ASCII letters, digits, underscore. Umlauts only in labels.
- Point tags come in pairs: what it is (Control, Measurement, Setpoint, Status, Alarm, Switch)
  and which property (Light, Temperature, Humidity, Power, Energy, Opening, LowBattery ...).
- `{channel="binding:type:id:channel"}` links to a device, `{synonyms="Funzel"}` adds everyday names.
- Give numbers a dimension: Number:Temperature, Number:Power, Number:Energy.
