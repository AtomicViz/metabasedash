# icdkit

ICD-as-code for binary telemetry and command packets.

An interface control document usually ends up as three things that drift apart: a Word or PDF document, a parser written by one team, and a spreadsheet someone uses to check compatibility. icdkit keeps one YAML file as the source and derives the rest from it:

- `validate` checks the ICD for mistakes (overlapping fields, enum values that do not fit, ranges outside the type, unknown requirement IDs).
- `doc` writes a Markdown and a self-contained HTML ICD with bit-level layout tables.
- `encode` / `decode` pack and unpack frames, check the CRC, and flag out-of-range values.
- `diff` compares two versions of an ICD and says which changes break existing software.
- `trace` produces a requirements traceability matrix and lists uncovered requirements.

It is a small, stdlib-only Python package (PyYAML for reading the ICD files). The bit packing is implemented in the package, not delegated to a library.

The bundled example is fictional: a radiometer payload called LUMEN-2 for a fictional customer, with 4 packets (housekeeping, status, two commands) and 18 customer requirements.

## Quickstart

```
cd icdkit
pip install -e '.[dev]'      # installs the `icdkit` command and pytest
python -m pytest -q          # 471 tests
```

Validate the example:

```
$ icdkit validate examples/lumen2_icd_v1.yaml
LUMEN-2 Payload v1.0: 4 packet(s), 0 error(s), 0 warning(s)
```

Encode a housekeeping frame from engineering units, then decode it:

```
$ icdkit encode examples/lumen2_icd_v1.yaml --packet HK_TLM --spaced --json '{"uptime_s":3600,"bus_voltage":28.05,"temp_detector":-12.5,"temp_electronics":41.25,"power_state":"OPERATE","heater_on":"HEATER_ON","cmd_count":17,"cmd_reject_count":2,"fault_flags":0}'
01 00 00 0e 10 af 50 f3 8a 57 11 02 00 00 00 04 c2

$ icdkit decode examples/lumen2_icd_v1.yaml --hex "01 00 00 0e 10 af 50 f3 8a 57 11 02 00 00 00 04 c2"
HK_TLM (id 0x01, telemetry, 17 bytes)
  uptime_s          3600 s
  bus_voltage       28.05 V  (raw 2805)
  temp_detector     -12.5 degC  (raw -50)
  temp_electronics  41.25 degC  (raw 165)
  power_state       OPERATE
  heater_on         HEATER_ON
  cmd_count         17
  cmd_reject_count  2
  fault_flags       0
  CRC-16/CCITT-FALSE  OK (frame 0x04C2, computed 0x04C2)
```

Encoding refuses values outside the valid range unless you pass `--force`:

```
$ icdkit encode examples/lumen2_icd_v1.yaml --packet CMD_SET_EXPOSURE --json '{"exposure_ms":900,"gain":8,"arm_key":"A55A"}'
error: cannot encode CMD_SET_EXPOSURE:
  CMD_SET_EXPOSURE.exposure_ms: value 900 is outside valid range [0.1, 500.0] (use --force to encode anyway)
```

Compare the two bundled versions. `diff` exits 1 when anything is breaking:

```
$ icdkit diff examples/lumen2_icd_v1.yaml examples/lumen2_icd_v2.yaml
LUMEN-2 Payload: v1.0 -> v2.0

BREAKING (5)
  HK_TLM.bus_voltage                 field-resized            resized from 12 to 14 bits
  HK_TLM.power_state                 enum-reassigned          enum SAFE reassigned from 4 to 7
  STATUS_TLM.cal_lamp                field-removed            field removed (was at bit 11 (byte 1.3), width 1)
  STATUS_TLM.line_rate_hz            calibration-changed      calibration changed: scale 0.1 offset 0 -> scale 0.05 offset 0
  STATUS_TLM.fw_version              type-changed             type changed bytes[3] -> string[3]

COMPATIBLE (8)
  CMD_RESET_COUNTERS                 packet-added             packet 0x83 added
  HK_TLM.power_state                 enum-added               enum value 5 (DEGRADED) added
  HK_TLM.heater_duty                 field-added-in-spare     new field added in previously spare bits (bit 112 (byte 14.0), 8 bits)
  STATUS_TLM                         description-changed      packet description changed
  STATUS_TLM.mode                    enum-added               enum value 4 (DIAGNOSTIC) added
  STATUS_TLM.mode                    description-changed      description changed
  STATUS_TLM.fw_version              description-changed      description changed
  CMD_SET_MODE.mode                  enum-added               enum value 4 (DIAGNOSTIC) added

5 breaking, 8 compatible change(s)
```

Requirements traceability (output shortened here; the last lines are what matter):

```
$ icdkit trace examples/lumen2_icd_v1.yaml
...
HEO-IF-040  STATUS_TLM.cal_lamp
              The payload shall provide a calibration lamp on/off control.
HEO-IF-060  ** NOT COVERED **
              The payload shall report focal-plane vacuum pressure in housekeeping.
HEO-IF-061  ** NOT COVERED **
              The payload shall accept a time-tag synchronisation command.

Covered: 16 of 18 requirements
Uncovered: HEO-IF-060, HEO-IF-061
```

Documentation (`-o` is the output directory; a generated copy of the example is in `examples/docs/`):

```
$ icdkit doc examples/lumen2_icd_v1.yaml -o out
wrote out/lumen_2_payload_icd_v1.0.md
wrote out/lumen_2_payload_icd_v1.0.html
```

Validation errors point at the packet and field:

```
$ icdkit validate examples/broken_example.yaml
ERROR   E-RANGE-TYPE   DEMO.a: range [0, 300] exceeds what uint8 can represent [0, 255]
ERROR   E-ENUM-VALUE   DEMO.b: enum value 4 (HIGH) does not fit in 2 bits (0..3)
ERROR   E-OVERLAP      DEMO.c: overlap in bits 12-15: a occupies 8-15, c occupies 12-19
ERROR   E-OVERLAP      DEMO.c: overlap in bits 16-17: b occupies 16-17, c occupies 12-19
ERROR   E-REQ-UNKNOWN  DEMO: unknown requirement id HEO-IF-999
Demo v0.1: 1 packet(s), 5 error(s), 0 warning(s)
```

## Commands and exit codes

| Command | Purpose | Exit codes |
|---|---|---|
| `icdkit validate ICD [--strict]` | Schema and semantic checks | 0 clean, 1 errors (or warnings with `--strict`), 2 file unreadable |
| `icdkit doc ICD [-o DIR] [--format md\|html\|both] [--name BASE]` | Generate documents | 0, or 2 if the ICD has errors |
| `icdkit encode ICD --packet NAME_OR_ID (--json STR \| --json-file F) [--out F] [--force] [--spaced]` | Values to frame; hex on stdout | 0, 1 on bad values |
| `icdkit decode ICD (--hex HEX \| --file F) [--packet NAME_OR_ID] [--json]` | Frame to engineering units | 0 clean, 1 out-of-range / unknown enum / nonzero spare, 2 CRC mismatch or unusable frame |
| `icdkit diff OLD NEW [--json]` | Classify changes | 0 only compatible changes, 1 any breaking, 2 file errors |
| `icdkit trace ICD [--format text\|md\|json] [--fail-on-uncovered]` | Traceability matrix | 0 (1 with `--fail-on-uncovered` if any uncovered) |

All commands accept `--requirements FILE` to override the requirements file named in the ICD. `python -m icdkit` works the same as `icdkit`.

## Format reference

An ICD is one YAML file with an `icd` header and a list of `packets`.

```yaml
icd:
  name: LUMEN-2 Payload            # required
  version: "1.0"                   # required (quote it)
  customer: Some Customer
  description: text
  requirements_file: reqs.yaml     # path relative to this file
  packet_id_bits: 8                # 1..32, default 8
  byte_order: big                  # default for packets: big | little

packets:
  - id: 0x01                       # required, unique, must fit in packet_id_bits
    name: HK_TLM                   # required, identifier, unique
    direction: telemetry           # required: telemetry | command
    byte_order: big                # optional, overrides icd.byte_order
    length_bytes: 20               # optional; total frame length incl. CRC. Default: smallest that fits
    crc16: ccitt-false             # optional: true | algorithm name | {algorithm: name}
    requirements: [REQ-1]          # optional
    description: text
    fields: [...]
```

Frame layout:

- Bit offset 0 is the most significant bit of byte 0. Offsets in the model and in generated documents are absolute from the start of the frame.
- Every frame starts with the packet ID in the first `packet_id_bits` bits. The ID is implicit: do not list it as a field. It is shown as the `packet_id` row in generated tables.
- Fields are laid out one after another unless a field gives an explicit `offset` (in bits). Fields may be any width and need not be byte aligned.
- Bits not covered by a field are transmitted as 0. `validate` warns about gaps inside a packet. Use a `spare` field to make reserved bits explicit.
- The CRC-16, if configured, is the last two bytes of the frame and covers all earlier bytes. It is stored in the packet's byte order.
- CRC algorithms: `ccitt-false` (poly 0x1021, init 0xFFFF; default), `xmodem`, `arc`, `modbus`. Check values for "123456789" are tested (0x29B1, 0x31C3, 0xBB3D, 0x4B37).

Field keys:

| Key | Applies to | Meaning |
|---|---|---|
| `name` | all (optional for `spare`) | identifier, unique within the packet |
| `type` | all | `uint`, `int`, `float32`, `float64`, `enum`, `bytes`, `string`, `spare` |
| `bits` | `uint`, `int`, `enum`, `spare` | width, 1..64 (`int` needs at least 2) |
| `length` | `bytes`, `string` | length in bytes |
| `offset` | all | absolute start bit; default is the end of the previous field |
| `units` | all | text, shown in docs and decode output |
| `calibration` | `uint`, `int` | `{scale: s, offset: o}`; engineering value = raw * s + o |
| `range` | numeric | `[min, max]` in engineering units; checked on encode (error) and decode (flag) |
| `values` | `enum` | mapping of integer to name, e.g. `{0: IDLE, 1: RUN}` |
| `requirements` | all | list of requirement IDs this field traces to |
| `description` | all | text |

Notes on types:

- Integers are two's complement for `int`. Non-byte-aligned and odd-width fields are packed MSB first.
- `byte_order: little` is accepted only if every numeric, enum and float field is byte aligned and a whole number of bytes wide. `validate` rejects anything else (`E-BYTEORDER`). `bytes` and `string` are always in transmission order.
- Enum names must be strings. In YAML, bare `ON`, `OFF`, `YES`, `NO` are booleans, so quote them.
- `string` is ASCII, padded with NUL bytes on encode, trailing NULs stripped on decode. `bytes` values are hex strings (spaces and a leading `0x` allowed) or lists of ints.
- Encoding needs every non-spare field. Enum fields accept the name or the integer.

Requirements file:

```yaml
requirements:
  - {id: REQ-1, text: "The payload shall ...", category: telemetry}
```

### Validation codes

| Code | Meaning |
|---|---|
| `E-SCHEMA` | missing/unknown keys, wrong value types, unknown field type |
| `E-DUP-PACKET`, `E-DUP-FIELD` | duplicate packet id/name, duplicate field name |
| `E-PACKET-ID` | packet id does not fit `packet_id_bits` |
| `E-BITS` | width out of range, float width mismatch, missing length |
| `E-OVERLAP` | fields overlap each other, the packet ID, or the CRC |
| `E-LENGTH` | `length_bytes` too small for fields (and CRC) |
| `E-ENUM-VALUE`, `E-ENUM-DUP` | enum value does not fit in `bits` or is negative; duplicate enum name |
| `E-RANGE-ORDER`, `E-RANGE-TYPE` | min > max; range outside what the type (after calibration) can represent |
| `E-CAL` | zero scale, calibration on a non-integer field |
| `E-BYTEORDER` | little-endian packet with a field that is not byte aligned |
| `E-REQ-UNKNOWN` | requirement ID not in the requirements file |
| `W-GAP`, `W-NO-TRACE`, `W-REQ-UNCHECKED` | warnings: uncovered bits, packet with no requirement refs, IDs referenced but no requirements file |

### How `diff` classifies changes

Packets are matched by ID, fields by name. Spare fields are ignored except as free space.

Breaking: packet removed; direction, byte order, CRC or frame length changed; field removed, moved, resized or type-changed; calibration or units changed; enum value removed, renamed or reassigned; a new field that uses bits of an existing field or lies beyond the old frame length.

Compatible: packet added or renamed; new enum value; field added entirely within bits that were spare or unused; changes to descriptions, requirement traces or valid ranges.

A renamed field is reported as a removal plus an addition.

## Limits

This is an MVP. Things it does not do:

- Layout is fixed. No variable-length fields, arrays, repeated groups, optional fields, or fields whose meaning depends on another field (no CCSDS-style secondary headers, no multiplexed packets). The only header is the leading packet ID.
- Bit numbering is MSB-first only. There is no LSB-first mode for bit fields, and no per-field byte order other than the packet default.
- Integer and enum widths are capped at 64 bits. Calibrated integers are converted through 64-bit floats, so raw values above 2^53 will not round-trip exactly.
- CRC-16 only (four algorithms), always as the final two bytes. No CRC-32, checksums, or CRC placed elsewhere.
- Encoding rejects out-of-range values unless `--force`; decoding only flags them. Range and unit checks are not conversions: units are labels.
- No streaming or framing: `decode` takes exactly one whole frame. Input is hex or a binary file.
- `diff` checks the interface layout, not semantics. It cannot tell that two fields swapped meaning without changing layout, and it treats range changes as compatible.
- Error messages name the packet and field but not YAML line numbers.
- The HTML output is a static document with tables; there is no bit-map diagram.
- The example ICD and requirements are made up and do not describe a real system.

## Layout of the repo

```
src/icdkit/    model.py (parse), validate.py, codec.py (bit packing), crc.py,
               docgen.py, diff.py, trace.py, cli.py
examples/      lumen2_icd_v1.yaml, lumen2_icd_v2.yaml, lumen2_requirements.yaml,
               broken_example.yaml, docs/ (generated from v1)
tests/         pytest suite
```
