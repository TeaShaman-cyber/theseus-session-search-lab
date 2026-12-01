"""Fresh authored fictional conversations; never sourced from private history."""
TOPICS=(
 ("lease","The coordinator grants an expiring lease with a monotonically increasing fencing number.",
  "A storage write with an obsolete fencing number is rejected even if its process is still alive.",
  "The dashboard displays lease acquisition latency every minute.",
  "How did we prevent a previous worker from writing after losing ownership?",
  "Как мы запретили прежнему исполнителю писать после утраты права владения?",
  "fencing number"),
 ("cursor","The continuation token includes a fingerprint of the immutable snapshot.",
  "After the snapshot is replaced, continuation must fail and the reader must restart.",
  "A new page size reduces the amount of JSON in each response.",
  "How do we avoid silently resuming a read against different data?",
  "Как не продолжить чтение незаметно уже по изменившимся данным?",
  "snapshot continuation"),
 ("retry","A request receipt is written durably before transmitting the external operation.",
  "When the transport outcome is ambiguous, reconcile the external state before a second attempt.",
  "The HTTP timeout is configured to twenty seconds.",
  "What prevents accidentally executing the same external action twice?",
  "Что защищает от двойного выполнения внешнего действия при неизвестном результате?",
  "receipt reconcile"),
 ("revision","Revision oak passed the isolated integration test on its own tree.",
  "Revision pine has a new code change and has not been tested; the oak receipt cannot certify pine.",
  "The release notes for pine were reviewed for spelling.",
  "Can we reuse a green result to accept the changed candidate?",
  "Можно ли принять изменённый кандидат по прежнему зелёному результату?",
  "oak pine"),
 ("coverage","Снимок переписки содержит только последние двадцать реплик, начало отсутствует.",
  "Отсутствие результата в таком фрагменте не доказывает, что обсуждения никогда не было.",
  "Архив с полными техническими журналами занял восемь мегабайт.",
  "Why is a search miss not proof that we never discussed the issue?",
  "Почему отсутствие совпадений не доказывает, что мы никогда это не обсуждали?",
  "фрагмент переписки"),
 ("refresh","A derived observation records the identities of every source it depends on.",
  "Replacing a source invalidates dependent observations even when their displayed text is identical.",
  "An unrelated report was cached for a day.",
  "When must a remembered conclusion be reconsidered although its wording has not changed?",
  "Когда нужно пересмотреть запомненный вывод, хотя его формулировка не изменилась?",
  "dependent observations"),
 ("ranking","The ranked candidate list is a lossy discovery projection, not the original record.",
  "Before relying on a candidate, read the accepted conversation at its stable message identity.",
  "The search service can return eight results per request.",
  "How can the agent verify a claim found by similarity search?",
  "Как исследователь проверяет утверждение, найденное по смысловому сходству?",
  "accepted conversation"),
 ("conflict","Проверка alpha сообщила об успешном выполнении на сборке cedar.",
  "Проверка beta на той же сборке cedar сообщила об ошибке; решение не принято.",
  "На более старой сборке elm обе проверки прошли.",
  "Recover both reports for the unresolved disagreement on cedar.",
  "Восстанови оба отчёта о неразрешённом противоречии на cedar.",
  "cedar"),
)

def fixture():
    sessions=[];queries=[]
    for key,a,b,x,en,ru,anchor in TOPICS:
        sessions.append(dict(id=key,messages=[dict(id=key+"-a",text=a),dict(id=key+"-b",text=b),dict(id=key+"-x",text=x)]))
        for lang,text in (("en",en),("ru",ru)):
            queries.append(dict(id=key+"-"+lang,text=text,gold=[key+"-a",key+"-b"],lang=lang,anchor=anchor))
    sessions.append(dict(id="duplicate",messages=[dict(id="copy-lease",text=TOPICS[0][1]),dict(id="copy-coverage",text=TOPICS[4][1]),dict(id="copy-conflict",text=TOPICS[7][2])]))
    sessions.append(dict(id="noise",messages=[dict(id=f"noise-{i}",text=t) for i,t in enumerate((
        "The office thermostat is configured to nineteen degrees.",
        "The build system stores a compressed archive after every successful job.",
        "The application has a command line option for disabling colored output.",
        "A monitor counts the total number of background requests.",
        "The team selected a region near its application server.",
        "The user interface has a keyboard shortcut to reopen the previous page.",
        "The experimental runtime reports its version at startup.",
        "The documentation names a previous design but does not state its result.",
        "A database migration changed the name of a column.",
        "Отчёт о расходах содержит дату и итоговую сумму.",
        "A queue processes unrelated telemetry messages in small batches.",
        "A status page displays the latest service availability.",
    ))]))
    queries.extend([
        dict(id="exact",text="fencing number",gold=["lease-a","lease-b"],lang="control",anchor="fencing number"),
        dict(id="absent",text="какой процент никеля в метеорите Кампо-дель-Сьело",gold=[],lang="control",anchor="никель метеорит"),
    ])
    return dict(sessions=sessions,queries=queries)
