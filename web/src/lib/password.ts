export const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

export function passwordChecks(password: string) {
  return {
    length: password.length >= 8 && password.length <= 128,
    letter: /[A-Za-z]/.test(password),
    number: /\d/.test(password),
  }
}

export function passwordReady(password: string) {
  const checks = passwordChecks(password)
  return checks.length && checks.letter && checks.number
}

export function nameError(value: string) {
  const name = value.trim().replace(/\s+/g, ' ')
  if (name.length < 2) return 'Enter your full name.'
  if (name.length > 80) return 'Use 80 characters or fewer.'
  return ''
}

export function emailError(value: string) {
  const email = value.trim()
  if (!email) return 'Enter your email address.'
  if (email.length > 254) return 'Use 254 characters or fewer.'
  if (!EMAIL_RE.test(email)) return 'Enter a valid email address.'
  return ''
}
