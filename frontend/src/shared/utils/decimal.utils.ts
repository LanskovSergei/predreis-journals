/**
 * Разбор дробного числа из поля ввода: запятая и точка равноправны.
 *
 * InputNumber из AntD по умолчанию понимает только точку: «36,6» превращал в 366,
 * упирался в максимум и подставлял 42,0. Медики пишут через запятую.
 */
export function parseDecimal(value?: string): string {
  return (value ?? '').replace(/,/g, '.').replace(/[^\d.-]/g, '')
}

/** Тот же разбор в виде, который ждёт `parser` у InputNumber (приведение типа — как в примерах AntD). */
export const decimalParser = parseDecimal as unknown as (value?: string) => number
