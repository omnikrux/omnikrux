"""Refuse YAML anchors and aliases in text a user pasted: nested aliases let a few hundred bytes
grow to gigabytes once the object is written out again."""

import yaml


class AliasFound(Exception):
    pass


class NoAliases:
    """Mix in before a loader. Stops at the first alias, in the same pass that loads."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise AliasFound
        return super().compose_node(parent, index)
