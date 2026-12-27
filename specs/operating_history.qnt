// Safety model for the local operating panel (D23 and D26).
// A session stands for an exercise, its viewer and role, and a scope revision.
// One delayed request can race the latest request. Key 0 means no request.
module operating_history {
  type Key = { session: int, month: int }
  pure val empty = { session: 0, month: 0 }

  var selected: Key
  var pending: Key
  var delayed: Key
  var displayed: Key
  var hasTemperature: bool
  var hasLife: bool

  action init = all {
    selected' = { session: 1, month: 1 },
    pending' = empty,
    delayed' = empty,
    displayed' = empty,
    hasTemperature' = false,
    hasLife' = false,
  }

  // Select a new month or session. One request may still finish out of order.
  action changeView(s: int, m: int): bool = all {
    selected' = { session: s, month: m },
    pending' = empty,
    delayed' = if (pending != empty) pending else delayed,
    displayed' = empty,
    hasTemperature' = false,
    hasLife' = false,
  }

  action issue = all {
    pending == empty,
    selected' = selected,
    pending' = selected,
    delayed' = delayed,
    displayed' = displayed,
    hasTemperature' = hasTemperature,
    hasLife' = hasLife,
  }

  // Only the first session has an operating grant. The assumed export has
  // temperature in both months, but publishes and delivers life in month 2.
  action receive(late: bool): bool = {
    val reply = if (late) delayed else pending
    val accept = not(late) and reply == selected
    val granted = reply.session == 1
    all {
      reply != empty,
      selected' = selected,
      pending' = if (late) pending else empty,
      delayed' = if (late) empty else delayed,
      displayed' = if (accept) reply else displayed,
      hasTemperature' = if (accept) granted else hasTemperature,
      hasLife' = if (accept) granted and reply.month >= 2 else hasLife,
    }
  }

  action step = any {
    nondet session = Set(1, 2).oneOf()
    nondet month = Set(1, 2).oneOf()
    changeView(session, month),
    issue,
    receive(false),
    receive(true),
  }

  val safe = and {
    displayed == empty or displayed == selected,
    hasTemperature implies (displayed != empty and selected.session == 1),
    hasLife implies (hasTemperature and selected.month == 2),
  }
}
