from setuptools import setup, find_packages

setup(
    name="agentrca",
    version="0.1.0",
    packages=find_packages(),
    install_requires=[
        "httpx",
        "e2b-code-interpreter"
    ],
    entry_points={
        "console_scripts": [
            "agentrca=cli.main:main"
        ]
    }
)
