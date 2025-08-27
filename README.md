# Machine-Readable File (MRF) Viewer

A Python tool for exploring and visualizing Machine-Readable Files (MRF) in JSON format, commonly used in healthcare price transparency data. This is a free to use, open-source project, made by [Keeper Health](https://www.keeperhealth.com/).

![MRF Viewer Demo](./demo.gif)

📺 **[Watch the intro video on YouTube](https://youtu.be/YOUR_VIDEO_ID)**

## Features

- 📁 **Tab completion** for easy directory navigation
- 🎨 **Syntax highlighting** for beautiful JSON visualization
- ⬅️➡️ **Arrow navigation** to navigate through files chunk by chunk
- 🔍 **Search functionality** to find content within large files
- ⚙️ **Adjustable chunks** to change view size on the fly
- 💾 **Smart caching** for improved performance with large files
- 🖥️ **Cross-platform** support (Windows, macOS, Linux)

## Installation

### Prerequisites

- Python 3.7 or higher

### Basic Installation

Clone the repository:
```bash
git clone https://github.com/stephenjarrell19/mrf_viewer.git
cd mrf_viewer
```

Install required dependencies:
```bash
pip install -r requirements.txt
```

### Optional Enhanced Features

For the best experience, install optional libraries:
```bash
pip install pygments colorama rich pyfiglet
```

## Usage

Run the explorer:
```bash
python explore_jsons.py
```

### Basic Operation

1. **Start the program** - Launch the explorer from your terminal
2. **Enter folder path** - Use tab completion to navigate to your JSON files folder
3. **Select a file** - Choose from the numbered list of JSON files
4. **Navigate content** - Use arrow keys to move through the file
5. **Search** - Use 'F' for full file search or 'O' for occurrence search with context

### Keyboard Controls

#### File List
- `1-n` - Select file number to view
- `C` - Change chunk size
- `S` - Rescan folder
- `F` - Full file search
- `O` - Occurrence search with context
- `Q` - Quit

#### File Viewer
- `←` - View previous chunk
- `→` - View next chunk
- `C` - Change chunk size
- `R` - Restart from beginning
- `B` - Back to file list
- `Q` - Quit

## Use Cases

### Healthcare Price Transparency
Perfect for exploring MRF (Machine-Readable Files) that healthcare providers and insurers publish for price transparency compliance.

### Large JSON Files
Efficiently browse through multi-gigabyte JSON files without loading them entirely into memory.

### Data Analysis
Search and explore JSON data structures with context-aware viewing.

## Technical Details

- **Chunked reading**: Handles files of any size by reading in configurable chunks
- **Smart caching**: Recently viewed chunks are cached for faster navigation
- **Unicode support**: Properly handles UTF-8 encoded content with error recovery
- **Memory efficient**: Uses streaming and deque for optimal memory usage

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Author

Stephen Jarrell

## Acknowledgments

- Built for exploring healthcare price transparency data
- Optimized for MRF (Machine-Readable Files) exploration