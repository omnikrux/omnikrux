"""Search text typed in the box, turned into what a provider can run."""

import re

from omnikrux.email.providers import Query

TOKEN = re.compile(
    r'(?P<key>from|to|subject):(?P<value>"[^"]*"|\S+)|(?P<attach>has:attachment(?!\S))|"[^"]*"|\S+',
    re.IGNORECASE,
)


def parse_query(text: str) -> Query:
    query, rest = Query(), []
    for match in TOKEN.finditer(text):
        value = match["value"].strip('"') if match["key"] else ""
        if match["key"] and value:  # an empty value is plain text, not a filter that finds nothing
            key = match["key"].lower()
            setattr(query, "from_" if key == "from" else key, value)
        elif match["attach"]:
            query.has_attachment = True
        else:
            # a quoted phrase becomes plain words on every provider
            rest.append(match[0] if match["key"] else match[0].strip('"'))
    query.text = " ".join(rest)
    return query
