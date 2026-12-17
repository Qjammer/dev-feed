from dev_feed.config import BitbucketConfig, GitHubConfig, JiraConfig, Settings

settings = Settings(
    providers=[
        GitHubConfig(),
        BitbucketConfig(),
        JiraConfig(
            site="example.atlassian.net",
            cloud_id="00000000-0000-0000-0000-000000000000",
            email="user@example.com",
        ),
    ]
)
