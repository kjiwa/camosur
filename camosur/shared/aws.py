"""boto3 clients for short API calls."""


def client(service: str, **kwargs):
    """A `service` client that times out in seconds; boto3 is imported on first use."""
    import boto3
    from botocore.config import Config

    return boto3.client(
        service,
        config=Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 3}),
        **kwargs,
    )
