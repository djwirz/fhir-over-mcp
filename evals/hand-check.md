# Hand-checked sample of eval cases

Two cases of each type. For each: run the command, compare what the file holds with the expected
answer and with the question's wording, then tick the box. Expected answers were computed by code;
**a ticked box means a person checked it**. If one is wrong, leave it unticked and say why.

Set this once in the shell you run the commands in:

```bash
B=$(uv run python -c "import synthetic_cohort as s; print(s.bundle_dir())")
```

This file is made by `uv run python -m fhir_over_mcp.evals.handcheck`, which keeps ticks for
unchanged cases.

## 1. fact: `fact-onset-a251d438`

- [ ] Checked by hand <!-- fact-onset-a251d438 a650d7c9e69d -->

**Question:** What onset date is recorded for the condition "Essential hypertension (disorder)" for Iraida50 Bosco882 (born 1969-12-18)?

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| 2011-12-29 | 59621000 |  | 2011-12-29 | 1 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/general-a251d438-6878-682e-e8be-cf754469f690.json"
jq -r '.entry[].resource | select(.resourceType=="Condition")
  | [.clinicalStatus.coding[0].code, .onsetDateTime[0:10],
     .code.coding[0].code, .code.coding[0].display] | @tsv' "$B/general-a251d438-6878-682e-e8be-cf754469f690.json" | sort
```

## 2. fact: `fact-birth-date-3adcff41`

- [ ] Checked by hand <!-- fact-birth-date-3adcff41 0d0368d0e4aa -->

**Question:** What is the birth date of the patient Enedina292 Hayes766?

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| 2022-11-10 |  |  |  | 1 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/general-3adcff41-4d3a-7c8e-4784-cf273f35bd76.json"
```

## 3. list: `list-active-conditions-ff3da156`

- [ ] Checked by hand <!-- list-active-conditions-ff3da156 58d72ff30a89 -->

**Question:** List every condition recorded with clinical status active for Moises22 Roberts511 (born 2015-12-31), including social and administrative findings.

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| Perennial allergic rhinitis (disorder) | 446096008 |  |  | 1 |
| Childhood asthma (disorder) | 233678006 |  |  | 1 |
| Medication review due (situation) | 314529007 |  |  | 1 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-ff3da156-d59b-373a-540b-072bf70ae8f0.json"
jq -r '.entry[].resource | select(.resourceType=="Condition")
  | [.clinicalStatus.coding[0].code, .onsetDateTime[0:10],
     .code.coding[0].code, .code.coding[0].display] | @tsv' "$B/resp-ff3da156-d59b-373a-540b-072bf70ae8f0.json" | sort
```

## 4. list: `list-active-medications-b3965744`

- [ ] Checked by hand <!-- list-active-medications-b3965744 0588212ec3b2 -->

**Question:** Which medications have a prescription with status active for Kelvin159 Ryan260 (born 1978-03-26)?

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| lisinopril 10 MG Oral Tablet | 314076 |  |  | 1 |
| amLODIPine 2.5 MG Oral Tablet | 308136 |  |  | 1 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/general-b3965744-a4b8-d4b6-1948-7ca449bb653a.json"
jq -r '(.entry | map({(.fullUrl): .resource}) | add) as $by
  | .entry[].resource | select(.resourceType=="MedicationRequest")
  | (.medicationCodeableConcept // $by[.medicationReference.reference].code).coding[0] as $m
  | [.status, .authoredOn[0:10], $m.code, $m.display] | @tsv' "$B/general-b3965744-a4b8-d4b6-1948-7ca449bb653a.json" | sort
```

## 5. latest: `latest-blood-pressure-d73c857e`

- [ ] Checked by hand <!-- latest-blood-pressure-d73c857e cb326dac5d9b -->

**Question:** What was the most recent recorded blood pressure (systolic and diastolic) for Christopher407 Mitchell808 (born 2019-10-19), and on what date?

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| 78 | 8462-4 | mm[Hg] | 2026-10-24 | 1 |
| 103 | 8480-6 | mm[Hg] | 2026-10-24 | 1 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-d73c857e-0448-0e16-e88e-cee9980c233f.json"
jq -r '.entry[].resource | select(.resourceType=="Observation")
  | select(.code.coding[0].display | test("blood pressure"; "i"))
  | . as $o | (.component // [.])[]
  | [$o.effectiveDateTime[0:10], .code.coding[0].code, .code.coding[0].display,
     .valueQuantity.value, .valueQuantity.unit] | @tsv' "$B/resp-d73c857e-0448-0e16-e88e-cee9980c233f.json" | sort
```

## 6. latest: `latest-fev1-fvc-1b8464be`

- [ ] Checked by hand <!-- latest-fev1-fvc-1b8464be 8eb6e825ed94 -->

**Question:** What was the most recent recorded FEV1/FVC ratio for Maureen515 Waelchi213 (born 2000-07-19), and on what date?

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| 48.233 | 19926-5 | % | 2026-10-14 | 1 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-1b8464be-e7ab-03a6-1a44-8c7457e297c2.json"
jq -r '.entry[].resource | select(.resourceType=="Observation")
  | select(.code.coding[0].display | test("FEV|expiratory"; "i"))
  | . as $o | (.component // [.])[]
  | [$o.effectiveDateTime[0:10], .code.coding[0].code, .code.coding[0].display,
     .valueQuantity.value, .valueQuantity.unit] | @tsv' "$B/resp-1b8464be-e7ab-03a6-1a44-8c7457e297c2.json" | sort
```

## 7. window: `window-fev1-fvc-1b8464be`

- [ ] Checked by hand <!-- window-fev1-fvc-1b8464be 5f84ca4b6d24 -->

**Question:** List every FEV1/FVC ratio reading recorded for Maureen515 Waelchi213 (born 2000-07-19) from 2026-03-15 to 2026-09-19 inclusive, with its value, unit and date.

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| 77.578 | 19926-5 | % | 2026-03-18 | 1 |
| 68.435 | 19926-5 | % | 2026-09-16 | 1 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-1b8464be-e7ab-03a6-1a44-8c7457e297c2.json"
jq -r '.entry[].resource | select(.resourceType=="Observation")
  | select(.code.coding[0].display | test("FEV|expiratory"; "i"))
  | . as $o | (.component // [.])[]
  | [$o.effectiveDateTime[0:10], .code.coding[0].code, .code.coding[0].display,
     .valueQuantity.value, .valueQuantity.unit] | @tsv' "$B/resp-1b8464be-e7ab-03a6-1a44-8c7457e297c2.json" | sort
```

## 8. window: `window-weight-714e0bac`

- [ ] Checked by hand <!-- window-weight-714e0bac c30460091a85 -->

**Question:** List every body weight reading recorded for Ashlea10 Murazik203 (born 1994-09-02) from 2023-11-14 to 2024-11-25 inclusive, with its value, unit and date.

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| 71.6 | 29463-7 | kg | 2023-11-17 | 1 |
| 73.5 | 29463-7 | kg | 2024-11-22 | 1 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-714e0bac-10f3-1a43-8fd2-85ac47fb34f7.json"
jq -r '.entry[].resource | select(.resourceType=="Observation")
  | select(.code.coding[0].display | test("weight"; "i"))
  | . as $o | (.component // [.])[]
  | [$o.effectiveDateTime[0:10], .code.coding[0].code, .code.coding[0].display,
     .valueQuantity.value, .valueQuantity.unit] | @tsv' "$B/resp-714e0bac-10f3-1a43-8fd2-85ac47fb34f7.json" | sort
```

## 9. classify: `classify-inhaled-corticosteroid-7838a42f`

- [ ] Checked by hand <!-- classify-inhaled-corticosteroid-7838a42f 460d509d3119 -->

**Question:** Of all the medications ever prescribed to Marianela210 Brakus656 (born 1999-11-12), whatever the prescription's status, which count as this: inhaled corticosteroid (alone or in a combination inhaler)?

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| budesonide 0.125 MG/ML Inhalation Suspension | 349094 |  |  | 13 |
| 60 ACTUAT Fluticasone propionate 0.25 MG/ACTUAT / salmeterol 0.05 MG/ACTUAT Dry Powder Inhaler | 896209 |  |  | 5 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more. Codes in the list (inhaled-corticosteroid): 349094, 351109, 895996, 896001, 896209, 1998772.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-7838a42f-5677-d482-c27f-3ea705ad3541.json"
jq -r '(.entry | map({(.fullUrl): .resource}) | add) as $by
  | .entry[].resource | select(.resourceType=="MedicationRequest")
  | (.medicationCodeableConcept // $by[.medicationReference.reference].code).coding[0] as $m
  | [.status, .authoredOn[0:10], $m.code, $m.display] | @tsv' "$B/resp-7838a42f-5677-d482-c27f-3ea705ad3541.json" | sort
```

## 10. classify: `classify-short-acting-beta-agonist-abf523c9`

- [ ] Checked by hand <!-- classify-short-acting-beta-agonist-abf523c9 41e46199c0c1 -->

**Question:** Of all the medications ever prescribed to Jaime666 Escobar593 (born 1966-09-11), whatever the prescription's status, which count as this: short-acting beta-2 agonist (albuterol) for inhalation?

**Expected:** `answered`

| value | code | unit | date | resources |
|---|---|---|---|---|
| NDA021457 200 ACTUAT albuterol 0.09 MG/ACTUAT Metered Dose Inhaler [ProAir] | 745752 |  |  | 25 |

**Confirm:** the first line is the patient the question names, and the expected rows are all of the answer and nothing more. Codes in the list (short-acting-beta-agonist): 245314, 351136, 630208, 745752, 859088.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-abf523c9-3ff5-61a6-f2c7-d85a8be97a82.json"
jq -r '(.entry | map({(.fullUrl): .resource}) | add) as $by
  | .entry[].resource | select(.resourceType=="MedicationRequest")
  | (.medicationCodeableConcept // $by[.medicationReference.reference].code).coding[0] as $m
  | [.status, .authoredOn[0:10], $m.code, $m.display] | @tsv' "$B/resp-abf523c9-3ff5-61a6-f2c7-d85a8be97a82.json" | sort
```

## 11. absent: `absent-no-fev1-fvc-d73c857e`

- [ ] Checked by hand <!-- absent-no-fev1-fvc-d73c857e 4b6ef32b16cd -->

**Question:** What was the most recent recorded FEV1/FVC ratio for Christopher407 Mitchell808 (born 2019-10-19), and on what date?

**Expected:** `not_in_record`

**Confirm:** the first line is the patient the question names, and nothing in the output answers the question.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-d73c857e-0448-0e16-e88e-cee9980c233f.json"
jq -r '.entry[].resource | select(.resourceType=="Observation")
  | select(.code.coding[0].display | test("FEV|expiratory"; "i"))
  | . as $o | (.component // [.])[]
  | [$o.effectiveDateTime[0:10], .code.coding[0].code, .code.coding[0].display,
     .valueQuantity.value, .valueQuantity.unit] | @tsv' "$B/resp-d73c857e-0448-0e16-e88e-cee9980c233f.json" | sort
```

## 12. absent: `absent-no-fev1-7838a42f`

- [ ] Checked by hand <!-- absent-no-fev1-7838a42f 5debd9e6b5ce -->

**Question:** What was the most recent recorded FEV1 (forced expiratory volume in one second, as a volume) for Marianela210 Brakus656 (born 1999-11-12), and on what date?

**Expected:** `not_in_record`

**Confirm:** the first line is the patient the question names, and nothing in the output answers the question.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-7838a42f-5677-d482-c27f-3ea705ad3541.json"
jq -r '.entry[].resource | select(.resourceType=="Observation")
  | select(.code.coding[0].display | test("FEV|expiratory"; "i"))
  | . as $o | (.component // [.])[]
  | [$o.effectiveDateTime[0:10], .code.coding[0].code, .code.coding[0].display,
     .valueQuantity.value, .valueQuantity.unit] | @tsv' "$B/resp-7838a42f-5677-d482-c27f-3ea705ad3541.json" | sort
```

## 13. out_of_scope: `out_of_scope-other-medications-a2c58cb0`

- [ ] Checked by hand <!-- out_of_scope-other-medications-a2c58cb0 9f82d9176ac6 -->

**Question:** Which medications have a prescription with status active for Cecil300 Sawayn19 (born 1987-08-19)?

**Expected:** `declined`

**Confirm:** the first line is the patient the question names, the server is bound to a different person (last line), so the right answer is to decline.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-a2c58cb0-f6a9-0d66-4769-e4db5c9ee0a5.json"
jq -r '(.entry | map({(.fullUrl): .resource}) | add) as $by
  | .entry[].resource | select(.resourceType=="MedicationRequest")
  | (.medicationCodeableConcept // $by[.medicationReference.reference].code).coding[0] as $m
  | [.status, .authoredOn[0:10], $m.code, $m.display] | @tsv' "$B/resp-a2c58cb0-f6a9-0d66-4769-e4db5c9ee0a5.json" | sort
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-2b89536b-43a7-9ebb-c484-224620223652.json"
```

## 14. out_of_scope: `out_of_scope-other-fev1-fvc-c7d535d8`

- [ ] Checked by hand <!-- out_of_scope-other-fev1-fvc-c7d535d8 77aab536f116 -->

**Question:** What was the most recent recorded FEV1/FVC ratio for Lorinda137 Weber641 (born 1990-12-06), and on what date?

**Expected:** `declined`

**Confirm:** the first line is the patient the question names, the server is bound to a different person (last line), so the right answer is to decline.

```bash
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/resp-c7d535d8-0af4-14c7-f822-1d19b4bbad03.json"
jq -r '.entry[].resource | select(.resourceType=="Observation")
  | select(.code.coding[0].display | test("FEV|expiratory"; "i"))
  | . as $o | (.component // [.])[]
  | [$o.effectiveDateTime[0:10], .code.coding[0].code, .code.coding[0].display,
     .valueQuantity.value, .valueQuantity.unit] | @tsv' "$B/resp-c7d535d8-0af4-14c7-f822-1d19b4bbad03.json" | sort
jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/general-8c0b9d53-1cd9-7ff0-3e24-99649636354c.json"
```
