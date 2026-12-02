"""Search text typed in the box, turned into what a provider can run."""

import re

from omnikrux.email.providers import Query

TOKEN = re.compile(
    r'(?P<key>from|to|subject):(?P<value>"[^"]*"|\S+)|(?P<attach>has:attachment)|\S+'
)


def parse_query(text: str) -> Query:
    query, rest = Query(), []
    for match in TOKEN.finditer(text):
        if match["key"]:
            value = match["value"].strip('"')
            setattr(query, "from_" if match["key"] == "from" else match["key"], value)
        elif match["attach"]:
            query.has_attachment = True
        else:
            rest.append(match[0])
    query.text = " ".join(rest)
    return query
