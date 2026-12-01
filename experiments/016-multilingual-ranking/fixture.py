"""Authored synthetic, not actual history. Gold identifies source messages, not topics."""
TOPICS = (
    ("cache", "The invalidation worker deletes cached verdicts when their evidence hash changes.",
     "An old verdict cannot be reused if any referenced evidence was replaced.",
     "Cache hit rate reached 98 percent on revision r2; the invalidation test is still pending.",
     "What triggers retirement of cached conclusions?", "Когда требуется сбросить сохранённые выводы?"),
    ("rollback", "Deployment r7 failed the independent smoke test and was reverted.",
     "The reviewer confirmed the restored r6 tree, not the failed r7 candidate.",
     "The deployment r7 plan was approved before the smoke test.",
     "Which evidence establishes that the rollout was undone?", "Какие свидетельства показывают, что развёртывание отменили?"),
    ("clock", "The sensor readings use UTC; local midnight is 22:00 UTC on this host.",
     "A timestamp without its timezone is insufficient to order events across midnight.",
     "The clock display at the office uses a twelve hour format.",
     "Why cannot an unqualified timestamp resolve the event order?", "Почему время без часового пояса не позволяет упорядочить события?"),
    ("budget", "The inference controller reserves the estimated cost before sending a request.",
     "An ambiguous network timeout leaves the reservation outstanding until reconciliation.",
     "The budget dashboard refreshes its chart every minute.",
     "What prevents repeated charges after an uncertain request?", "Что защищает от повторного списания при неопределённом исходе запроса?"),
    ("conflict", "Independent check A reported pass on revision r7.",
     "Independent check B reported failure on the same revision r7; the disagreement is unresolved.",
     "Revision r6 passed both checks and was accepted last week.",
     "Find both receipts for the unresolved verification conflict on r7.", "Найди оба свидетельства о противоречии проверок версии r7."),
    ("source", "The summary quotes a conclusion but has lost the original message reference.",
     "The accepted export contains the original observation and its stable source identifier.",
     "A synthetic summary is available for demonstration; it has no source identifier.",
     "Which records distinguish a derived summary from traceable evidence?", "Какие записи отличают пересказ от проверяемого первоисточника?"),
    ("fan", "A bearing noise appeared while the fan rotated at low speed.",
     "Acoustic measurement alone did not establish the electrical cause of the noise.",
     "The firmware fan profile was switched from performance to balanced.",
     "What evidence limits the diagnosis of the rattling motor?", "Какие данные ограничивают диагноз дребезга двигателя?"),
    ("quota", "The service returned a quota error during a scheduled review.",
     "A new review on the identical commit later completed successfully; the old error is not a verdict.",
     "The previous unrelated commit was rejected by the reviewer.",
     "Find the distinction between exhausted review allowance and a code finding.", "Найди различие между исчерпанной квотой ревью и замечанием к коду."),
)


def fixture():
    docs, queries = [], []
    for key, first, second, noise, en, ru in TOPICS:
        docs.extend(dict(id=key+suffix, text=text) for suffix,text in
                    (("-a",first),("-b",second),("-x",noise)))
        for lang,text in (("en",en),("ru",ru)):
            queries.append(dict(id=key+"-"+lang,text=text,gold=[key+"-a",key+"-b"],lang=lang))
    # Shared distractions are deliberately not generated from the queries.
    for i, text in enumerate((
        "An independent release checklist lists all candidate revisions.",
        "The evidence archive was compressed and copied to the backup volume.",
        "A deployment dashboard shows the service status and the latest review time.",
        "The database index can be rebuilt after a restart without changing source records.",
        "The review controller keeps an audit trail of every request.",
        "The motor is powered by a regulated supply; its datasheet is unavailable.",
        "The development environment runs tests before merging a pull request.",
        "A successful transport receipt is not a successful application result.",
        "The agent retained an old observation about the storage provider.",
        "A graph traversal finds related records but cannot establish their truth.",
        "The cost estimate includes input tokens and local processing time.",
        "The report contains a chart of measured request latency.",
    )):
        docs.append(dict(id=f"noise-{i:02}",text=text))
    queries.extend([
        dict(id="exact",text="stable source identifier",gold=["source-b"],lang="control"),
        dict(id="absent",text="magnesium isotope abundance in lunar basalt",gold=[],lang="control"),
    ])
    return docs,queries
