import { type Lifecycle, type SpecBody, type Specification, toSpecification } from './catalog';
import { patchJson, postJson, request } from './client';
import { PATHS } from './paths';

// Product specifications (TMF620): records only, billing never reads them.

// --- product specifications (TMF620): records only, billing never reads them ---

/** Text, subscriber-number requirement and descriptive characteristics edited by the UI.
 * An empty optional text is null on edit (merge patch removes it) and left out on create. */
export interface SpecificationFields {
  /** The network profile (docs/decisions/network.md): comma-separated values per profile
   * name, the first the default; '' = the specification does not declare it. */
  network?: Record<string, string>;
  name: string;
  description: string;
  brand: string;
  version: string;
  productNumber: string;
  lifecycleStatus: Lifecycle;
  requiresNumber: boolean;
  requiresImsi?: boolean;
  characteristics: CharacteristicFields[];
}

export interface CharacteristicFields {
  name: string;
  valueType: string;
  description: string;
  configurable: boolean;
  values: string;
  original?: NonNullable<SpecBody['productSpecCharacteristic']>[number];
}

/** The network profile characteristics (app/network/profile.py): integers of zero or more,
 * flags 0 or 1. A specification declaring any makes its offerings network lines. */
export const NETWORK_PROFILE: { name: string; label: string; flag: boolean }[] = [
  { name: 'dataAllowanceMb', label: 'Data allowance (MB)', flag: false },
  { name: 'dataCapMb', label: 'Data cap (MB)', flag: false },
  { name: 'throttleKbps', label: 'Throttle speed (kbps)', flag: false },
  { name: 'voiceMinutes', label: 'Voice minutes', flag: false },
  { name: 'smsCount', label: 'SMS count', flag: false },
  { name: 'hotspot', label: 'Hotspot (0 or 1)', flag: true },
  { name: 'international', label: 'International (0 or 1)', flag: true },
  { name: 'voicemail', label: 'Voicemail (0 or 1)', flag: true },
  { name: 'dataPool', label: 'Data pool (0 or 1)', flag: true },
  // the line can make Wi-Fi calls and needs an E911 address (issues 201 and 384)
  { name: 'wifiCalling', label: 'Wi-Fi calling (0 or 1)', flag: true },
  // roaming and international passes (issue 200, docs/decisions/network.md)
  { name: 'roaming', label: 'Roaming (0 or 1)', flag: true },
  { name: 'roamingDataMb', label: 'Roaming data (MB)', flag: false },
  { name: 'roamingMinutes', label: 'Roaming minutes', flag: false },
  { name: 'roamingSmsCount', label: 'Roaming SMS count', flag: false },
  { name: 'internationalMinutes', label: 'International minutes', flag: false },
];
export const PROFILE_NAMES = NETWORK_PROFILE.map((p) => p.name);

type SpecCharacteristic = NonNullable<SpecBody['productSpecCharacteristic']>[number];

function valuesOf(c: Partial<SpecCharacteristic>): string {
  return (c.characteristicValueSpecification ?? [])
    .map((v) => String('value' in v ? v.value : ''))
    .join(', ');
}

/** The profile values the specification declares, by name ('' = not declared). */
export function networkFields(spec: Specification | null): Record<string, string> {
  const out: Record<string, string> = {};
  for (const { name } of NETWORK_PROFILE)
    out[name] = valuesOf(
      (spec?.productSpecCharacteristic ?? []).find((c) => c.name === name) ?? {},
    );
  return out;
}

/** Each filled value is an integer, 0 or 1 for a flag; at least one when filled. */
export function validNetwork(network: Record<string, string> | undefined): boolean {
  return NETWORK_PROFILE.every(({ name, flag }) => {
    const text = (network?.[name] ?? '').trim();
    return (
      text === '' ||
      text.split(',').every((value) => {
        const v = value.trim();
        return (
          /^\d+$/.test(v) && Number.isSafeInteger(Number(v)) && (!flag || v === '0' || v === '1')
        );
      })
    );
  });
}

function networkDocuments(
  network: Record<string, string> | undefined,
  before: Specification | null,
) {
  return NETWORK_PROFILE.flatMap(({ name }) => {
    const text = (network?.[name] ?? '').trim();
    if (text === '') return [];
    const original = (before?.productSpecCharacteristic ?? []).find((c) => c.name === name);
    if (
      original !== undefined &&
      valuesOf(original) ===
        text
          .split(',')
          .map((v) => v.trim())
          .join(', ')
    )
      return [original];
    return [
      {
        ...(original ?? {}),
        '@type': 'CharacteristicSpecification',
        name,
        valueType: 'integer',
        configurable: false,
        characteristicValueSpecification: text.split(',').map((value, index) => ({
          '@type': 'IntegerCharacteristicValueSpecification',
          valueType: 'integer',
          isDefault: index === 0,
          value: Number(value.trim()),
        })),
      },
    ];
  });
}

function allCharacteristicDocuments(form: SpecificationFields, before: Specification | null) {
  return [
    ...characteristicDocuments(form.characteristics),
    ...networkDocuments(form.network, before),
  ];
}

export function characteristicFields(spec: Specification | null): CharacteristicFields[] {
  return (spec?.productSpecCharacteristic ?? [])
    .filter((c) => !PROFILE_NAMES.includes(c.name ?? ''))
    .map((c) => ({
      name: c.name ?? '',
      valueType: c.valueType ?? 'string',
      description: c.description ?? '',
      configurable: c.configurable ?? false,
      values: (c.characteristicValueSpecification ?? [])
        .map((v) => String('value' in v ? v.value : ''))
        .join(', '),
      original: c,
    }));
}

export function characteristicDocuments(rows: CharacteristicFields[]) {
  return rows.map((row) => {
    if (row.original) {
      const initial = characteristicFields({
        productSpecCharacteristic: [row.original],
      } as Specification)[0];
      if (JSON.stringify(row) === JSON.stringify(initial)) return row.original;
    }
    return {
      ...row.original,
      '@type': row.original?.['@type'] ?? 'CharacteristicSpecification',
      name: row.name.trim(),
      description: row.description.trim(),
      valueType: row.valueType,
      configurable: row.configurable,
      characteristicValueSpecification:
        row.values.trim() === ''
          ? []
          : row.values.split(',').map((text, index) => ({
              '@type':
                row.valueType === 'boolean'
                  ? 'BooleanCharacteristicValueSpecification'
                  : row.valueType === 'integer'
                    ? 'IntegerCharacteristicValueSpecification'
                    : 'StringCharacteristicValueSpecification',
              valueType: row.valueType,
              isDefault: index === 0,
              value:
                row.valueType === 'boolean'
                  ? text.trim() === 'true'
                  : row.valueType === 'integer'
                    ? Number(text.trim())
                    : text.trim(),
            })),
    };
  });
}

const SPEC_TEXT = ['description', 'brand', 'version', 'productNumber'] as const;

export async function createSpecification(form: SpecificationFields): Promise<Specification> {
  const body: Record<string, unknown> = {
    '@type': 'ProductSpecification',
    name: form.name.trim(),
    lifecycleStatus: form.lifecycleStatus,
  };
  for (const key of SPEC_TEXT) if (form[key].trim()) body[key] = form[key].trim();
  const required = [form.requiresNumber && 'msisdn', form.requiresImsi && 'imsi'].filter(Boolean);
  if (required.length)
    body.resourceSpecification = required.map((id) => ({
      id,
      '@type': 'ResourceSpecificationRef',
    }));
  const documents = allCharacteristicDocuments(form, null);
  if (documents.length) body.productSpecCharacteristic = documents;
  return toSpecification(await postJson<SpecBody>(PATHS.specifications, body));
}

/** Only the fields that differ from `before`; null = nothing changed. */
export function specificationChanges(
  before: Specification,
  form: SpecificationFields,
): Record<string, unknown> | null {
  const changes: Record<string, unknown> = {};
  if (form.name.trim() !== before.name) changes.name = form.name.trim();
  for (const key of SPEC_TEXT) {
    const now = form[key].trim();
    if (now !== (before[key] ?? '')) changes[key] = now === '' ? null : now;
  }
  if (form.lifecycleStatus !== before.status) changes.lifecycleStatus = form.lifecycleStatus;
  const had = (id: string) => (before.resourceSpecification ?? []).some((ref) => ref.id === id);
  const wanted = { msisdn: form.requiresNumber, imsi: form.requiresImsi ?? had('imsi') };
  if (had('msisdn') !== wanted.msisdn || had('imsi') !== wanted.imsi)
    changes.resourceSpecification = [
      ...(before.resourceSpecification ?? []).filter(
        (ref) => ref.id !== 'msisdn' && ref.id !== 'imsi',
      ),
      ...(['msisdn', 'imsi'] as const)
        .filter((id) => wanted[id])
        .map((id) => ({ id, '@type': 'ResourceSpecificationRef' })),
    ];
  const networkChanged =
    form.network !== undefined &&
    JSON.stringify(NETWORK_PROFILE.map((p) => (form.network?.[p.name] ?? '').trim())) !==
      JSON.stringify(NETWORK_PROFILE.map((p) => networkFields(before)[p.name]));
  if (
    networkChanged ||
    JSON.stringify(form.characteristics) !== JSON.stringify(characteristicFields(before))
  ) {
    // keep the entries the form does not edit (and the unchanged profile ones) as loaded
    changes.productSpecCharacteristic = allCharacteristicDocuments(
      { ...form, network: form.network ?? networkFields(before) },
      before,
    );
  }
  return Object.keys(changes).length === 0 ? null : changes;
}

export async function patchSpecification(
  id: string,
  changes: Record<string, unknown>,
): Promise<void> {
  await patchJson(`${PATHS.specifications}/${id}`, changes);
}

export async function deleteSpecification(id: string): Promise<void> {
  await request('DELETE', `${PATHS.specifications}/${id}`);
}
