// The operating panel (D23 and D26). A session abstracts one exercise,
// visitor, role and scope revision. Attempt numbers distinguish retries.
module operating_history {
  type Key = { session: int, month: int, attempt: int }
  pure val empty = { session: 0, month: 0, attempt: 0 }

  var selected: Key
  var pending: Key
  var older: Key
  var oldest: Key
  var displayed: Key
  var failed: bool
  var hasTemperature: bool
  var hasLife: bool
  var hasSulfur: bool

  action init = all {
    selected' = empty,
    pending' = empty,
    older' = empty,
    oldest' = empty,
    displayed' = empty,
    failed' = false,
    hasTemperature' = false,
    hasLife' = false,
    hasSulfur' = false,
  }

  // Changing month or session and retrying use the same request protocol.
  // Keep up to two cancelled requests whose responses can still arrive.
  action request(s: int, m: int): bool = {
    val key = { session: s, month: m, attempt: selected.attempt + 1 }
    all {
      pending == empty or older == empty or oldest == empty,
      selected' = key,
      pending' = key,
      older' = if (pending != empty) pending else older,
      oldest' = if (pending != empty and older != empty) older else oldest,
      displayed' = empty,
      failed' = false,
      hasTemperature' = false,
      hasLife' = false,
      hasSulfur' = false,
    }
  }

  // The current effect may commit a result. A cancelled effect cannot,
  // even after returning to the same session and month.
  action receive(slot: int, ok: bool, temp: bool, life: bool, sulfur: bool): bool = {
    val reply = if (slot == 0) pending else if (slot == 1) older else oldest
    val accept = reply == selected
    val allowed = ok and reply.session == 1
    all {
      reply != empty,
      selected' = selected,
      pending' = if (slot == 0) empty else pending,
      older' = if (slot == 1) empty else older,
      oldest' = if (slot == 2) empty else oldest,
      displayed' = if (accept) (if (ok) reply else empty) else displayed,
      failed' = if (accept) not(ok) else failed,
      hasTemperature' = if (accept) allowed and temp else hasTemperature,
      hasSulfur' = if (accept) allowed and sulfur else hasSulfur,
      hasLife' = if (accept) allowed and temp and life and reply.month >= 2 else hasLife,
    }
  }

  action step = any {
    nondet session = Set(1, 2).oneOf()
    nondet month = Set(1, 2, 3).oneOf()
    request(session, month),
    nondet slot = Set(0, 1, 2).oneOf()
    nondet ok = Bool.oneOf()
    nondet temp = Bool.oneOf()
    nondet life = Bool.oneOf()
    nondet sulfur = Bool.oneOf()
    receive(slot, ok, temp, life, sulfur),
  }

  val safe = and {
    displayed == empty or displayed == selected,
    (failed or pending != empty) implies displayed == empty,
    failed implies pending == empty,
    (hasTemperature or hasSulfur or hasLife) implies (displayed != empty and selected.session == 1),
    hasLife implies (hasTemperature and selected.month >= 2),
  }
}
