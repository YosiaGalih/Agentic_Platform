import { existsSync, readFileSync } from 'node:fs';
import { resolve as resolvePath } from 'node:path';

/**
 * Checks a value against a schema of the committed OpenAPI document (api/openapi.v1.json), so a test can
 * prove that what the UI sends is what the API declares. It covers the JSON Schema the API's request models
 * use: $ref, anyOf, enum, const, type, required, properties, additionalProperties, propertyNames, min/max, lengths,
 * pattern and the uuid format. Anything else in a schema fails loudly instead of being skipped.
 */

type Schema = Record<string, unknown>;

/** The document is at the repository root; tests run from frontend/ (or, by hand, from the root). */
const DOCUMENT_PATH = [resolvePath(process.cwd(), '../api/openapi.v1.json'), resolvePath(process.cwd(), 'api/openapi.v1.json')].find(
  (candidate) => existsSync(candidate),
);
if (!DOCUMENT_PATH) {
  throw new Error('api/openapi.v1.json not found: run the tests from frontend/');
}
const document = JSON.parse(readFileSync(DOCUMENT_PATH, 'utf8')) as {
  components: { schemas: Record<string, Schema> };
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const UNDERSTOOD = new Set([
  '$ref',
  'anyOf',
  'enum',
  'const',
  'type',
  'required',
  'properties',
  'additionalProperties',
  'items',
  'minimum',
  'maximum',
  'multipleOf',
  'minLength',
  'maxLength',
  'minItems',
  'maxItems',
  'minProperties',
  'maxProperties',
  'propertyNames',
  'pattern',
  'format',
  'title',
  'description',
  'default',
]);

function resolve(schema: Schema): Schema {
  const ref = schema.$ref;
  if (typeof ref !== 'string') {
    return schema;
  }
  const name = ref.replace('#/components/schemas/', '');
  const target = document.components.schemas[name];
  if (!target) {
    throw new Error(`unknown schema ${ref}`);
  }
  return target;
}

function typeMatches(type: unknown, value: unknown): boolean {
  switch (type) {
    case undefined:
      return true;
    case 'null':
      return value === null;
    case 'string':
      return typeof value === 'string';
    case 'boolean':
      return typeof value === 'boolean';
    case 'number':
      return typeof value === 'number' && Number.isFinite(value);
    case 'integer':
      return Number.isInteger(value);
    case 'array':
      return Array.isArray(value);
    case 'object':
      return typeof value === 'object' && value !== null && !Array.isArray(value);
    default:
      throw new Error(`unsupported type ${String(type)}`);
  }
}

function check(raw: Schema, value: unknown, path: string, errors: string[]): void {
  const schema = resolve(raw);
  for (const key of Object.keys(schema)) {
    if (!UNDERSTOOD.has(key)) {
      throw new Error(`${path}: the schema uses "${key}", which this checker does not understand`);
    }
  }
  if (Array.isArray(schema.anyOf)) {
    const matches = (schema.anyOf as Schema[]).some((option) => {
      const optionErrors: string[] = [];
      check(option, value, path, optionErrors);
      return optionErrors.length === 0;
    });
    if (!matches) {
      errors.push(`${path}: matches none of anyOf`);
    }
    return;
  }
  if (!typeMatches(schema.type, value)) {
    errors.push(`${path}: expected ${String(schema.type)}, got ${JSON.stringify(value)}`);
    return;
  }
  if (Array.isArray(schema.enum) && !schema.enum.includes(value)) {
    errors.push(`${path}: ${JSON.stringify(value)} is not one of ${JSON.stringify(schema.enum)}`);
  }
  if ('const' in schema && schema.const !== value) {
    errors.push(`${path}: ${JSON.stringify(value)} is not ${JSON.stringify(schema.const)}`);
  }
  if (typeof value === 'number') {
    if (typeof schema.minimum === 'number' && value < schema.minimum) {
      errors.push(`${path}: ${value} < minimum ${schema.minimum}`);
    }
    if (typeof schema.maximum === 'number' && value > schema.maximum) {
      errors.push(`${path}: ${value} > maximum ${schema.maximum}`);
    }
    // Pydantic's `multiple_of` on whole numbers (e.g. a DP percentage in steps of 5).
    if (typeof schema.multipleOf === 'number' && value % schema.multipleOf !== 0) {
      errors.push(`${path}: ${value} is not a multiple of ${schema.multipleOf}`);
    }
  }
  if (typeof value === 'string') {
    const length = [...value].length;
    if (typeof schema.minLength === 'number' && length < schema.minLength) {
      errors.push(`${path}: shorter than ${schema.minLength}`);
    }
    if (typeof schema.maxLength === 'number' && length > schema.maxLength) {
      errors.push(`${path}: longer than ${schema.maxLength}`);
    }
    // The API's patterns are ECMAScript-compatible (Pydantic writes them as JSON Schema `pattern`).
    if (typeof schema.pattern === 'string' && !new RegExp(schema.pattern, 'u').test(value)) {
      errors.push(`${path}: does not match ${schema.pattern}`);
    }
    if (schema.format === 'uuid' && !UUID.test(value)) {
      errors.push(`${path}: not a uuid`);
    }
  }
  if (Array.isArray(value)) {
    if (typeof schema.minItems === 'number' && value.length < schema.minItems) {
      errors.push(`${path}: fewer than ${schema.minItems} items`);
    }
    if (typeof schema.maxItems === 'number' && value.length > schema.maxItems) {
      errors.push(`${path}: more than ${schema.maxItems} items`);
    }
    if (schema.items) {
      value.forEach((item, index) => check(schema.items as Schema, item, `${path}.${index}`, errors));
    }
  }
  if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
    const record = value as Record<string, unknown>;
    const properties = (schema.properties ?? {}) as Record<string, Schema>;
    for (const name of (schema.required ?? []) as string[]) {
      if (!(name in record)) {
        errors.push(`${path}.${name}: required`);
      }
    }
    const count = Object.keys(record).length;
    if (typeof schema.minProperties === 'number' && count < schema.minProperties) {
      errors.push(`${path}: fewer than ${schema.minProperties} properties`);
    }
    if (typeof schema.maxProperties === 'number' && count > schema.maxProperties) {
      errors.push(`${path}: more than ${schema.maxProperties} properties`);
    }
    for (const [name, item] of Object.entries(record)) {
      if (typeof schema.propertyNames === 'object' && schema.propertyNames !== null) {
        check(schema.propertyNames as Schema, name, `${path}[${JSON.stringify(name)}]`, errors);
      }
      const property = properties[name];
      if (property) {
        check(property, item, `${path}.${name}`, errors);
      } else if (schema.additionalProperties === false) {
        errors.push(`${path}.${name}: not allowed`);
      } else if (typeof schema.additionalProperties === 'object' && schema.additionalProperties !== null) {
        // A map such as metadata categories: every value follows the one schema.
        check(schema.additionalProperties as Schema, item, `${path}.${name}`, errors);
      }
    }
  }
}

/** Why `value` is not a valid `name` of the API's OpenAPI document; empty when it is. */
export function schemaErrors(name: string, value: unknown): string[] {
  const schema = document.components.schemas[name];
  if (!schema) {
    throw new Error(`the OpenAPI document has no schema ${name}`);
  }
  const errors: string[] = [];
  check(schema, value, name, errors);
  return errors;
}

/** The values of an enum of the document, so a list of words can be held against it. */
export function schemaEnum(name: string): unknown[] {
  return (document.components.schemas[name]?.enum as unknown[] | undefined) ?? [];
}
