import assert from 'node:assert/strict'
import { test } from 'node:test'
import { carriesEventSignupDraft, resolvePendingAction } from '../companion.js'

const draft = { action_type: 'event_register', stage: 'collecting' }

test('正式学生确认请假和投诉时原样保留待办操作', () => {
  const leave = { action_type: 'leave_create' }
  const feedback = { action_type: 'feedback_create' }
  assert.strictEqual(resolvePendingAction('student', undefined, leave), leave)
  assert.strictEqual(resolvePendingAction('student', 'feedback', feedback), feedback)
  assert.equal(resolvePendingAction('guest', undefined, leave), undefined)
  assert.equal(resolvePendingAction('prospect', 'faq', draft), undefined)
  assert.strictEqual(resolvePendingAction('prospect', undefined, draft), draft)
})

test('项目或 FAQ 入口不会承接旧活动报名卡', () => {
  assert.equal(carriesEventSignupDraft('course_recommend', draft), false)
  assert.equal(carriesEventSignupDraft('faq', draft), false)
  assert.equal(carriesEventSignupDraft('business_query', draft), false)
})

test('活动报名入口和无入口的报名接续保留活动报名卡', () => {
  assert.equal(carriesEventSignupDraft('event_signup', draft), true)
  assert.equal(carriesEventSignupDraft(undefined, draft), true)
  assert.equal(carriesEventSignupDraft('event_signup', { action_type: 'leave_create' }), false)
  assert.equal(carriesEventSignupDraft('event_signup', undefined), false)
})
