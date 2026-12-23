import os
import tempfile
import unittest
from pathlib import Path

import config
import db

try:
    from cryptography.fernet import Fernet
except ImportError:
    Fernet = None


@unittest.skipIf(Fernet is None, "cryptography não instalado")
class DbCryptoTests(unittest.TestCase):
    def setUp(self):
        self._chave_antes = config.DB_CRYPTO_KEY
        config.DB_CRYPTO_KEY = Fernet.generate_key().decode()

    def tearDown(self):
        config.DB_CRYPTO_KEY = self._chave_antes

    def test_roundtrip(self):
        segredo = b"conteudo do banco"
        cifrado = db.criptografar_bytes(segredo)
        self.assertNotIn(segredo, cifrado)
        self.assertEqual(db.descriptografar_bytes(cifrado), segredo)

    def test_chave_errada_nao_descriptografa(self):
        cifrado = db.criptografar_bytes(b"x")
        config.DB_CRYPTO_KEY = Fernet.generate_key().decode()
        with self.assertRaises(Exception):
            db.descriptografar_bytes(cifrado)

    def test_preparar_banco_restaura_plain_do_enc(self):
        pasta = Path(tempfile.mkdtemp(prefix="db_crypto_"))
        plain = pasta / "banco.db"
        plain.write_bytes(b"bytes-do-sqlite")
        enc = Path(db.caminho_enc(str(plain)))
        enc.write_bytes(db.criptografar_bytes(plain.read_bytes()))
        plain.unlink()
        antes = os.environ.get("DB_PATH")
        os.environ["DB_PATH"] = str(plain)
        try:
            db.preparar_banco()
            self.assertEqual(plain.read_bytes(), b"bytes-do-sqlite")
        finally:
            if antes is None:
                os.environ.pop("DB_PATH", None)
            else:
                os.environ["DB_PATH"] = antes


if __name__ == "__main__":
    unittest.main()
