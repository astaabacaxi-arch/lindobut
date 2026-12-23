"""Testa o link do servidor gravado no censo, isolado (sem cliente Discord)."""
import ast
from pathlib import Path
import unittest


source = (Path(__file__).resolve().parents[1] / "bot.py").read_text(encoding="utf-8")
tree = ast.parse(source)
nodes = [node for node in tree.body if (
    isinstance(node, ast.FunctionDef) and node.name == "_link_do_servidor"
)]
assert len(nodes) == 1, "_link_do_servidor não encontrado no bot.py"
namespace = {}
exec(compile(ast.Module(body=nodes, type_ignores=[]), "bot.py", "exec"), namespace)
link_do_servidor = namespace["_link_do_servidor"]


class Canal:
    def __init__(self, id):
        self.id = id


class Guild:
    def __init__(self, id, system_channel=None, text_channels=()):
        self.id = id
        self.system_channel = system_channel
        self.text_channels = list(text_channels)


class LinkServidorTests(unittest.TestCase):
    def test_prefere_canal_padrao(self):
        g = Guild(111, system_channel=Canal(222), text_channels=[Canal(333)])
        self.assertEqual(link_do_servidor(g), "https://discord.com/channels/111/222")

    def test_sem_padrao_usa_primeiro_canal_de_texto(self):
        g = Guild(111, text_channels=[Canal(333), Canal(444)])
        self.assertEqual(link_do_servidor(g), "https://discord.com/channels/111/333")

    def test_sem_canal_retorna_none(self):
        self.assertIsNone(link_do_servidor(Guild(111)))


if __name__ == "__main__":
    unittest.main()
