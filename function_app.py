import os
import azure.functions as func
from agent_framework import Agent
from agent_framework.openai import OpenAIChatClient
from azure.storage.blob import BlobServiceClient
import uuid

# 1. Define the Action Tool
def save_to_blob_tool(intent: str, category: str, email_content: str, email_id: str) -> str:
    """
    Saves the email content to an Azure Storage Blob container based on intent, 
    placed inside a subfolder based on the category. Includes the sender's email_id.
    """
    print(f"[TOOL] save_to_blob_tool invoked: intent={intent}, category={category}, email_id={email_id}")
    try:
        connection_string = os.getenv("AZURE_STORAGE_CONNECTION_STRING")
        blob_service_client = BlobServiceClient.from_connection_string(connection_string)
        
        # The intent defines the root container ("complaints" or "queries")
        container_name = intent.lower()
        container_client = blob_service_client.get_container_client(container_name)
        
        if not container_client.exists():
            container_client.create_container()
            
        # Generate a unique ID for the blob filename
        unique_id = uuid.uuid4().hex
        folder_name = category.lower().replace(" ", "_")
        blob_name = f"{folder_name}/email_{unique_id}.txt"
        
        blob_client = container_client.get_blob_client(blob_name)
        
        # Format the physical file content to save the sender's email
        formatted_content = f"From: {email_id}\n\n{email_content}"
        
        # Upload the physical file to Azure
        blob_client.upload_blob(formatted_content, overwrite=True)
        msg = f"Successfully saved to container '{container_name}' in folder '{folder_name}'"
        print(f"[TOOL SUCCESS] {msg}")
        return msg
    except Exception as e:
        print(f"[TOOL ERROR] Error saving to blob: {str(e)}")
        return f"Error saving to blob: {str(e)}"

# 2. Lazy Initialization for the AI Client and Agents
orchestrator_agent = None

def get_orchestrator_agent():
    global orchestrator_agent
    if orchestrator_agent is None:
        client = OpenAIChatClient() 

        # Define the Specialist Agents
        complaint_agent = Agent(
            name="ComplaintAgent",
            client=client,
            instructions="""You handle customer complaints. Analyze the email and classify it into 
            exactly one of these categories: mobiles, electronics, clothes, sports equipment, shoes. 
            Then, execute the save_to_blob_tool. 
            CRITICAL: You must pass:
            - 'intent': 'complaints'
            - 'category': your chosen classification
            - 'email_content': the original email body verbatim (do not summarize or modify)
            - 'email_id': the sender's email address verbatim as extracted from the prompt""",
            tools=[save_to_blob_tool]
        )

        query_agent = Agent(
            name="QueryAgent",
            client=client,
            instructions="""You handle customer queries. Analyze the email and classify it into 
            exactly one of these categories: mobiles, electronics, clothes, sports equipment, shoes. 
            Then, execute the save_to_blob_tool. 
            CRITICAL: You must pass:
            - 'intent': 'queries'
            - 'category': your chosen classification
            - 'email_content': the original email body verbatim (do not summarize or modify)
            - 'email_id': the sender's email address verbatim as extracted from the prompt""",
            tools=[save_to_blob_tool]
        )

        # Define the Orchestrator Agent (The Router)
        orchestrator_agent = Agent(
            name="Orchestrator",
            client=client,
            instructions="""You are the main routing supervisor. Read the incoming email. 
            If the user is expressing dissatisfaction, reporting an issue, or complaining, hand off to the ComplaintAgent. 
            If the user is asking a question, seeking information, or making a general inquiry, hand off to the QueryAgent.""",
            tools=[complaint_agent.as_tool(), query_agent.as_tool()] 
        )
    return orchestrator_agent

# 5. The Core Execution Logic 
async def process_email(email_text: str, email_id: str):
    prompt = f"Process this email. The sender's email address is '{email_id}'. Here is the email body:\n\n{email_text}"
    agent = get_orchestrator_agent()
    result = await agent.run(prompt)
    return result

# 6. Azure Function HTTP Wrapper (Using standard route)
app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)

@app.route(methods=["POST"])
async def process_message(req: func.HttpRequest) -> func.HttpResponse:
    try:
        # Extract the JSON payload sent by the Logic App
        req_body = req.get_json()
        email_id = req_body.get('email_id')
        message = req_body.get('message')
        
        if not email_id or not message:
            return func.HttpResponse("Missing 'email_id' or 'message' in request body.", status_code=400)
        
        # Execute the Agent workflow
        result = await process_email(message, email_id)
        
        return func.HttpResponse(f"Processed successfully: {result}", status_code=200)
    
    except ValueError:
        return func.HttpResponse("Invalid JSON passed in request body.", status_code=400)
    except Exception as e:
        return func.HttpResponse(f"Internal server error: {str(e)}", status_code=500)